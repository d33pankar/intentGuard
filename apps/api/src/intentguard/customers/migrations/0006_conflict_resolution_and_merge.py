"""Conflict resolution and merge records (ADR-0022): `IdentityConflict.verdict` and
`survivor`, and `customers_customermerge`, the append-only record of one customer
merged into another by redirection (ADR-0017). Reversing refuses while merge
records exist, as the other history tables' first migrations do; the append-only
trigger comes with 0007."""


def refuse_to_drop_history(apps, schema_editor):  # type: ignore[no-untyped-def]
    rows = apps.get_model("customers", "CustomerMerge").objects.count()
    if rows:
        raise RuntimeError(f"customers_customermerge holds {rows} row(s); reversing would drop them")


import django.db.models.deletion
import uuid
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('customers', '0005_backfill_conflict_fingerprints'),
        ('orgs', '0006_review_settings'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='identityconflict',
            name='survivor',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='customers.customer'),
        ),
        migrations.AddField(
            model_name='identityconflict',
            name='verdict',
            field=models.CharField(blank=True, default='', max_length=24),
        ),
        migrations.CreateModel(
            name='CustomerMerge',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid7, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('note', models.CharField(blank=True, max_length=1000)),
                ('flattened_ids', models.JSONField(blank=True, default=list)),
                ('actor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('conflict', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='merges', to='customers.identityconflict')),
                ('merged', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='merge', to='customers.customer')),
                ('org', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='%(class)s_set', to='orgs.organization')),
                ('survivor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='merges_in', to='customers.customer')),
            ],
            options={
                'ordering': ['-created_at'],
                'constraints': [models.UniqueConstraint(fields=('org', 'merged'), name='uniq_customermerge_org_merged')],
            },
        ),
            migrations.AddIndex(
            model_name="identityconflict",
            index=models.Index(fields=["org", "fingerprint"], name="ix_identityconflict_fprint"),
        ),
        migrations.RunPython(migrations.RunPython.noop, reverse_code=refuse_to_drop_history),
    ]
