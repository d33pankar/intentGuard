"""Backfills (ADR-0036, slice 4.11): `communications_backfill`, a model version scoring a
campaign's past communications in bulk as shadow assessments and nothing else, either one
job per communication (`jobs`) or through the provider's batch interface
(`provider_batch`). Mutable: its progress counts, its status and its provider batch change
as it runs. Its checks hold that what settled never exceeds what started, a batch id
belongs to a provider-batch backfill, a finished or failed one says when, and that one
backfill of a model and style on a campaign is unsettled at a time
(`uniq_backfill_unsettled`): what is waiting would otherwise be scored, and paid for, twice.

`communications_llmcall.purpose` also gains `backfill_batch`, the purpose of the rows a
provider-batch submission writes, one per request, in the transaction that records it: the
daily cap counts a request the day it is submitted. Only the field's choices and its CHECK
change; no row is rewritten. Reversed, the migration refuses while a backfill is recorded
(it is the record of what was sent where), and the CHECK returns to the old purposes, which
the database refuses while a `backfill_batch` row exists.

The earliest nodes that give each table it names, so reversing a later migration of those
apps never has to reverse this one."""

import django.db.models.deletion
import django.db.models.expressions
import uuid
from django.conf import settings
from django.db import migrations, models


def refuse_to_drop_backfills(apps, schema_editor):  # type: ignore[no-untyped-def]
    rows = apps.get_model("communications", "Backfill").objects.count()
    if rows:
        raise RuntimeError(f"communications_backfill holds {rows} row(s); reversing would drop them")


class Migration(migrations.Migration):

    dependencies = [
        ('catalog', '0001_initial'),
        ('communications', '0012_llm_calls'),
        ('modelregistry', '0001_initial'),
        ('orgs', '0001_initial'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='Backfill',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid7, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('prompt_style', models.CharField(blank=True, max_length=32)),
                ('range_from', models.DateTimeField()),
                ('range_to', models.DateTimeField()),
                ('limit', models.PositiveIntegerField()),
                ('mode', models.CharField(choices=[('jobs', 'One job per communication'), ('provider_batch', "The provider's batch interface")], max_length=16)),
                ('status', models.CharField(choices=[('running', 'Running'), ('completed', 'Completed'), ('cancelled', 'Cancelled'), ('failed', 'Failed')], default='running', max_length=16)),
                ('provider_batch_id', models.CharField(blank=True, max_length=200)),
                ('submitting_until', models.DateTimeField(blank=True, null=True)),
                ('submitted_at', models.DateTimeField(blank=True, null=True)),
                ('last_polled_at', models.DateTimeField(blank=True, null=True)),
                ('total', models.PositiveIntegerField(default=0)),
                ('done', models.PositiveIntegerField(default=0)),
                ('failed', models.PositiveIntegerField(default=0)),
                ('error_code', models.CharField(blank=True, max_length=40)),
                ('completed_at', models.DateTimeField(blank=True, null=True)),
            ],
            options={
                'ordering': ['-created_at', '-id'],
            },
        ),
        migrations.RunPython(migrations.RunPython.noop, reverse_code=refuse_to_drop_backfills),
        migrations.RemoveConstraint(
            model_name='llmcall',
            name='ck_llmcall_purpose',
        ),
        migrations.AlterField(
            model_name='llmcall',
            name='purpose',
            field=models.CharField(choices=[('scoring', 'Scoring'), ('shadow', 'Shadow'), ('backfill', 'Backfill'), ('backfill_batch', 'Backfill (provider batch)'), ('test', 'Test')], max_length=16),
        ),
        migrations.AddConstraint(
            model_name='llmcall',
            constraint=models.CheckConstraint(condition=models.Q(('purpose__in', ['scoring', 'shadow', 'backfill', 'backfill_batch', 'test'])), name='ck_llmcall_purpose'),
        ),
        migrations.AddField(
            model_name='backfill',
            name='campaign',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='catalog.campaign'),
        ),
        migrations.AddField(
            model_name='backfill',
            name='created_by',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='backfill',
            name='model_version',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='modelregistry.modelversion'),
        ),
        migrations.AddField(
            model_name='backfill',
            name='org',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='%(class)s_set', to='orgs.organization'),
        ),
        migrations.AddIndex(
            model_name='backfill',
            index=models.Index(fields=['org', 'model_version', '-created_at'], name='ix_backfill_org_model'),
        ),
        migrations.AddIndex(
            model_name='backfill',
            index=models.Index(condition=models.Q(('completed_at__isnull', True), ('mode', 'provider_batch')), fields=['created_at'], name='ix_backfill_unsettled_batch'),
        ),
        migrations.AddConstraint(
            model_name='backfill',
            constraint=models.CheckConstraint(condition=models.Q(('mode__in', ['jobs', 'provider_batch'])), name='ck_backfill_mode'),
        ),
        migrations.AddConstraint(
            model_name='backfill',
            constraint=models.CheckConstraint(condition=models.Q(('status__in', ['running', 'completed', 'cancelled', 'failed'])), name='ck_backfill_status'),
        ),
        migrations.AddConstraint(
            model_name='backfill',
            constraint=models.CheckConstraint(condition=models.Q(('limit__gte', 1), ('limit__lte', 10000)), name='ck_backfill_limit'),
        ),
        migrations.AddConstraint(
            model_name='backfill',
            constraint=models.CheckConstraint(condition=models.Q(('range_from__lt', models.F('range_to'))), name='ck_backfill_range'),
        ),
        migrations.AddConstraint(
            model_name='backfill',
            constraint=models.CheckConstraint(condition=models.Q(('done__lte', django.db.models.expressions.CombinedExpression(models.F('total'), '-', models.F('failed')))), name='ck_backfill_progress'),
        ),
        migrations.AddConstraint(
            model_name='backfill',
            constraint=models.CheckConstraint(condition=models.Q(('mode', 'provider_batch'), ('provider_batch_id', ''), _connector='OR'), name='ck_backfill_batch_mode'),
        ),
        migrations.AddConstraint(
            model_name='backfill',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('status__in', ['completed', 'failed']), _negated=True), ('completed_at__isnull', False), _connector='OR'), name='ck_backfill_completed_at'),
        ),
        migrations.AddConstraint(
            model_name='backfill',
            constraint=models.UniqueConstraint(condition=models.Q(('completed_at__isnull', True)), fields=('org', 'campaign', 'model_version', 'prompt_style'), name='uniq_backfill_unsettled'),
        ),
    ]
