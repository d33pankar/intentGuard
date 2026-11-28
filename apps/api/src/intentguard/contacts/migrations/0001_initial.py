"""Contact attempts (ADR-0020): one append-only row per outreach event."""

import django.db.models.deletion
import uuid
from django.db import migrations, models


def refuse_to_drop_history(apps, schema_editor):  # type: ignore[no-untyped-def]
    """Attempts are history (ADR-0020): a reverse that would drop them is refused (the
    append-only trigger of 0002 cannot stop a DROP TABLE)."""
    rows = apps.get_model("contacts", "ContactAttempt").objects.count()
    if rows:
        raise RuntimeError(f"contacts_contactattempt holds {rows} row(s); reversing would drop them")


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('catalog', '0003_policy_fks_protect'),
        ('customers', '0005_backfill_conflict_fingerprints'),
        ('orgs', '0006_review_settings'),
    ]

    operations = [
        migrations.CreateModel(
            name='ContactAttempt',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid7, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('event_id', models.CharField(max_length=128)),
                ('channel', models.CharField(choices=[('call', 'Call'), ('email', 'Email'), ('sms', 'Sms'), ('chat', 'Chat'), ('visit', 'Visit')], max_length=16)),
                ('outcome', models.CharField(choices=[('connected', 'Connected'), ('no_answer', 'No answer'), ('busy', 'Busy'), ('declined', 'Declined'), ('voicemail', 'Voicemail'), ('unreachable', 'Unreachable'), ('wrong_number', 'Wrong number')], max_length=16)),
                ('occurred_at', models.DateTimeField()),
                ('duration_seconds', models.PositiveIntegerField(blank=True, null=True)),
                ('agent_ref', models.CharField(blank=True, max_length=64)),
                ('source', models.CharField(choices=[('api', 'API'), ('import', 'File import')], max_length=16)),
                ('import_id', models.UUIDField(db_index=True, default=uuid.uuid7)),
                ('campaign', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='contact_attempts', to='catalog.campaign')),
                ('customer', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='contact_attempts', to='customers.customer')),
                ('org', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='%(class)s_set', to='orgs.organization')),
            ],
            options={
                'ordering': ['-occurred_at', '-id'],
                'indexes': [models.Index(fields=['org', 'customer', 'campaign', 'occurred_at'], name='ix_attempt_cust_camp_time'), models.Index(fields=['org', 'campaign', 'occurred_at'], name='ix_attempt_campaign_time'), models.Index(fields=['org', '-occurred_at', '-id'], name='ix_attempt_org_recent')],
                'constraints': [models.UniqueConstraint(fields=('org', 'event_id'), name='uniq_contactattempt_org_event'), models.CheckConstraint(condition=models.Q(('channel__in', ['call', 'email', 'sms', 'chat', 'visit'])), name='ck_contactattempt_channel'), models.CheckConstraint(condition=models.Q(('outcome__in', ['connected', 'no_answer', 'busy', 'declined', 'voicemail', 'unreachable', 'wrong_number'])), name='ck_contactattempt_outcome')],
            },
        ),
        migrations.RunPython(migrations.RunPython.noop, reverse_code=refuse_to_drop_history),
    ]
