"""LLM calls (ADR-0036): `communications_llmcall`, one row per request to an LLM
provider whatever came of it: the credential, the model version and the communication
(both null for a credential's test, `ck_llmcall_subject`), the purpose, the outcome, the
status code, the token counts and the latency. No text and no key. The daily cap counts
rows per credential and UTC day (`ix_llmcall_credential_created`).

A new table, so no existing row changes, and `trg_llmcall_append_only` refuses UPDATE
and DELETE (`intentguard_forbid_change`). Reversed, the migration refuses while a call is
recorded: the rows are the record of what was sent where."""

import django.db.models.deletion
import uuid
from django.db import migrations, models


APPEND_ONLY = """
CREATE TRIGGER trg_llmcall_append_only
    BEFORE UPDATE OR DELETE ON communications_llmcall
    FOR EACH ROW EXECUTE FUNCTION intentguard_forbid_change();
"""
DROP_APPEND_ONLY = "DROP TRIGGER IF EXISTS trg_llmcall_append_only ON communications_llmcall;"


def refuse_to_drop_history(apps, schema_editor):  # type: ignore[no-untyped-def]
    rows = apps.get_model("communications", "LlmCall").objects.count()
    if rows:
        raise RuntimeError(f"communications_llmcall holds {rows} row(s); reversing would drop them")


class Migration(migrations.Migration):

    dependencies = [
        ('communications', '0011_unguarded_recent'),
        # The earliest node that gives the model version table, so reversing a later
        # registry migration never has to reverse this one.
        ('modelregistry', '0001_initial'),
        ('catalog', '0002_policy_append_only'),  # creates intentguard_forbid_change()
        ('orgs', '0009_llm'),
    ]

    operations = [
        migrations.CreateModel(
            name='LlmCall',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid7, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('purpose', models.CharField(choices=[('scoring', 'Scoring'), ('shadow', 'Shadow'), ('backfill', 'Backfill'), ('test', 'Test')], max_length=16)),
                ('outcome', models.CharField(choices=[('ok', 'Answered'), ('invalid_output', 'Answer broke its schema'), ('refused', 'Model declined'), ('rate_limited', 'Rate limited'), ('auth', 'Credential refused'), ('timeout', 'Timed out'), ('error', 'Provider error')], max_length=16)),
                ('status_code', models.PositiveSmallIntegerField(blank=True, null=True)),
                ('input_tokens', models.PositiveIntegerField(blank=True, null=True)),
                ('output_tokens', models.PositiveIntegerField(blank=True, null=True)),
                ('latency_ms', models.PositiveIntegerField(default=0)),
                ('communication', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='llm_calls', to='communications.communication')),
                ('credential', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='orgs.providercredential')),
                ('model_version', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='modelregistry.modelversion')),
                ('org', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='%(class)s_set', to='orgs.organization')),
            ],
            options={
                'ordering': ['-created_at', '-id'],
                'indexes': [models.Index(fields=['credential', 'created_at'], name='ix_llmcall_credential_created'), models.Index(fields=['org', '-created_at'], name='ix_llmcall_org_created')],
                'constraints': [models.CheckConstraint(condition=models.Q(('purpose__in', ['scoring', 'shadow', 'backfill', 'test'])), name='ck_llmcall_purpose'), models.CheckConstraint(condition=models.Q(('outcome__in', ['ok', 'invalid_output', 'refused', 'rate_limited', 'auth', 'timeout', 'error'])), name='ck_llmcall_outcome'), models.CheckConstraint(condition=models.Q(models.Q(('communication__isnull', True), ('model_version__isnull', True), ('purpose', 'test')), models.Q(models.Q(('purpose', 'test'), _negated=True), ('communication__isnull', False), ('model_version__isnull', False)), _connector='OR'), name='ck_llmcall_subject')],
            },
        ),
        migrations.RunPython(migrations.RunPython.noop, reverse_code=refuse_to_drop_history),
        migrations.RunSQL(APPEND_ONLY, reverse_sql=DROP_APPEND_ONLY),
    ]
