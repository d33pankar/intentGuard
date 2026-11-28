"""LLM provider credentials and egress consent (ADR-0036).

`orgs_providercredential` holds an organization's key for an OpenAI-compatible endpoint,
sealed by `core.secrets` (`ciphertext`, `key_id`), with its endpoint checked against the
operator's allowlist at creation and rebuilt from its parts (`base_url`, `host`).
`trg_providercredential_pinned` refuses, at once, a change to its id, owner, provider,
endpoint, model, prefix or creator, an un-revoke, a secret written back after a
revocation, and any DELETE: its calls and its model versions name it.

`orgs_egressconsent` is an owner's consent to send text to a host, or its withdrawal,
append-only (`trg_egressconsent_append_only`, `intentguard_forbid_change`): the newest
row for an organization and a host is the state.

Both tables are new, so no existing row changes. Reversed, the migration refuses while
either holds a row: credentials and consents are a record of what was allowed."""

import django.db.models.deletion
import django.db.models.functions.datetime
import uuid
from django.conf import settings
from django.db import migrations, models


CONSENT_APPEND_ONLY = """
CREATE TRIGGER trg_egressconsent_append_only
    BEFORE UPDATE OR DELETE ON orgs_egressconsent
    FOR EACH ROW EXECUTE FUNCTION intentguard_forbid_change();
"""
DROP_CONSENT_APPEND_ONLY = (
    "DROP TRIGGER IF EXISTS trg_egressconsent_append_only ON orgs_egressconsent;"
)

# A credential's endpoint, model and owner never change, a revocation is final and its
# secret stays gone, and no row is deleted. Its label, cap, status (active to revoked),
# sealed secret (re-sealed by `rotate_credentials`) and usage fields may change.
CREDENTIAL_PINNED = """
CREATE OR REPLACE FUNCTION intentguard_providercredential_pinned() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'orgs_providercredential rows are kept (%)', OLD.id
            USING ERRCODE = 'integrity_constraint_violation',
                  CONSTRAINT = 'provider_credential_pinned';
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.org_id IS DISTINCT FROM OLD.org_id
       OR NEW.provider IS DISTINCT FROM OLD.provider
       OR NEW.base_url IS DISTINCT FROM OLD.base_url
       OR NEW.host IS DISTINCT FROM OLD.host
       OR NEW.model IS DISTINCT FROM OLD.model
       OR NEW.secret_prefix IS DISTINCT FROM OLD.secret_prefix
       OR NEW.created_by_id IS DISTINCT FROM OLD.created_by_id THEN
        RAISE EXCEPTION 'orgs_providercredential %: its owner, endpoint and model never change',
            OLD.id
            USING ERRCODE = 'integrity_constraint_violation',
                  CONSTRAINT = 'provider_credential_pinned';
    END IF;
    IF OLD.status = 'revoked' AND (
        NEW.status <> 'revoked'
        OR NEW.ciphertext <> ''
        OR NEW.revoked_at IS DISTINCT FROM OLD.revoked_at
    ) THEN
        RAISE EXCEPTION 'orgs_providercredential %: a revocation is final', OLD.id
            USING ERRCODE = 'integrity_constraint_violation',
                  CONSTRAINT = 'provider_credential_pinned';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""
CREATE_CREDENTIAL_PINNED = """
CREATE TRIGGER trg_providercredential_pinned
    BEFORE UPDATE OR DELETE ON orgs_providercredential
    FOR EACH ROW EXECUTE FUNCTION intentguard_providercredential_pinned();
"""
DROP_CREDENTIAL_PINNED = (
    "DROP TRIGGER IF EXISTS trg_providercredential_pinned ON orgs_providercredential;"
)


def refuse_to_drop_records(apps, schema_editor):  # type: ignore[no-untyped-def]
    for name in ("ProviderCredential", "EgressConsent"):
        rows = apps.get_model("orgs", name).objects.count()
        if rows:
            raise RuntimeError(f"orgs_{name.lower()} holds {rows} row(s); reversing would drop them")


class Migration(migrations.Migration):

    dependencies = [
        ('orgs', '0008_inbox'),
        ('catalog', '0002_policy_append_only'),  # creates intentguard_forbid_change()
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='EgressConsent',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid7, editable=False, primary_key=True, serialize=False)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now(), db_index=True)),
                ('host', models.CharField(max_length=300)),
                ('provider', models.CharField(choices=[('openai_compatible', 'OpenAI-compatible')], max_length=32)),
                ('action', models.CharField(choices=[('granted', 'Granted'), ('revoked', 'Revoked')], max_length=16)),
                ('statement_version', models.PositiveIntegerField(default=1)),
                ('actor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('org', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='%(class)s_set', to='orgs.organization')),
            ],
            options={
                'ordering': ['-created_at', '-id'],
                'indexes': [models.Index(fields=['org', 'host', '-created_at'], name='ix_egressconsent_org_host')],
                'constraints': [models.CheckConstraint(condition=models.Q(('action__in', ['granted', 'revoked'])), name='ck_egressconsent_action'), models.CheckConstraint(condition=models.Q(('provider__in', ['openai_compatible'])), name='ck_egressconsent_provider')],
            },
        ),
        migrations.CreateModel(
            name='ProviderCredential',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid7, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('provider', models.CharField(choices=[('openai_compatible', 'OpenAI-compatible')], max_length=32)),
                ('label', models.CharField(max_length=120)),
                ('base_url', models.CharField(max_length=2048)),
                ('host', models.CharField(max_length=300)),
                ('model', models.CharField(max_length=200)),
                ('ciphertext', models.TextField(blank=True)),
                ('key_id', models.CharField(blank=True, max_length=32)),
                ('secret_prefix', models.CharField(blank=True, max_length=8)),
                ('status', models.CharField(choices=[('active', 'Active'), ('revoked', 'Revoked')], default='active', max_length=16)),
                ('daily_request_cap', models.PositiveIntegerField(default=200)),
                ('revoked_at', models.DateTimeField(blank=True, null=True)),
                ('last_used_at', models.DateTimeField(blank=True, null=True)),
                ('last_error_code', models.CharField(blank=True, max_length=40)),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('org', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='%(class)s_set', to='orgs.organization')),
            ],
            options={
                'ordering': ['label'],
                'constraints': [models.UniqueConstraint(fields=('org', 'label'), name='uniq_providercredential_label'), models.CheckConstraint(condition=models.Q(('provider__in', ['openai_compatible'])), name='ck_providercredential_provider'), models.CheckConstraint(condition=models.Q(('status__in', ['active', 'revoked'])), name='ck_providercredential_status'), models.CheckConstraint(condition=models.Q(('daily_request_cap__gte', 1), ('daily_request_cap__lte', 100000)), name='ck_providercredential_cap'), models.CheckConstraint(condition=models.Q(models.Q(('revoked_at__isnull', True), ('status', 'active')), models.Q(('revoked_at__isnull', False), ('status', 'revoked')), _connector='OR'), name='ck_providercredential_revoked_at'), models.CheckConstraint(condition=models.Q(models.Q(models.Q(('ciphertext', ''), _negated=True), models.Q(('key_id', ''), _negated=True)), models.Q(('ciphertext', ''), ('key_id', ''), ('status', 'revoked')), models.Q(('ciphertext', ''), ('key_id', ''), ('secret_prefix', '')), _connector='OR'), name='ck_providercredential_sealed')],
            },
        ),
        migrations.RunPython(migrations.RunPython.noop, reverse_code=refuse_to_drop_records),
        migrations.RunSQL(CONSENT_APPEND_ONLY, reverse_sql=DROP_CONSENT_APPEND_ONLY),
        migrations.RunSQL(
            CREDENTIAL_PINNED,
            reverse_sql="DROP FUNCTION IF EXISTS intentguard_providercredential_pinned();",
        ),
        migrations.RunSQL(CREATE_CREDENTIAL_PINNED, reverse_sql=DROP_CREDENTIAL_PINNED),
    ]
