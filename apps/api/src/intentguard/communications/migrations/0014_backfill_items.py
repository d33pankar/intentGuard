"""Backfill items (ADR-0036, slice 4.11, fix round 1): `communications_backfillitem`, one row
per communication a backfill covers, written with the backfill and moved out of `pending` (or
`sent`) exactly once by a conditional UPDATE. The backfill's `done` and `failed` follow those
moves, so a job counted twice counts once, the backfill is over when no item is open, and a
provider batch's result is stored only for an item the batch was sent for.

`communications_backfill.upload_started_at` is set in the transaction that reserves a batch's
requests against the day's cap, just before the upload, and cleared when the provider's answer
shows it took nothing: a batch id still empty with it set is an upload whose outcome is
unknown, which is never sent again.

Both are new: slice 4.11 is unreleased, so no backfill exists that lacks its items. Reversed,
the table and the column are dropped, and the counts of a backfill still running are no longer
protected against a repeated job."""

import django.db.models.deletion
import uuid
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('communications', '0013_backfills'),
    ]

    operations = [
        migrations.AddField(
            model_name='backfill',
            name='upload_started_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.CreateModel(
            name='BackfillItem',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid7, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('status', models.CharField(choices=[('pending', 'Waiting'), ('sent', 'Sent'), ('done', 'Done'), ('failed', 'Failed'), ('skipped', 'Left out')], default='pending', max_length=16)),
                ('error_code', models.CharField(blank=True, max_length=40)),
                ('backfill', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='items', to='communications.backfill')),
                ('communication', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='communications.communication')),
                ('org', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='%(class)s_set', to='orgs.organization')),
            ],
            options={
                'ordering': ['created_at', 'id'],
                'indexes': [models.Index(fields=['backfill', 'status'], name='ix_backfillitem_status')],
                'constraints': [models.UniqueConstraint(fields=('backfill', 'communication'), name='uniq_backfillitem_communication'), models.CheckConstraint(condition=models.Q(('status__in', ['pending', 'sent', 'done', 'failed', 'skipped'])), name='ck_backfillitem_status'), models.CheckConstraint(condition=models.Q(('status', 'failed'), ('error_code', ''), _connector='OR'), name='ck_backfillitem_code')],
            },
        ),
    ]
