"""Conflict dedupe (ADR-0020): `fingerprint`, one value per disagreement (the
organization, the normalized phone and email, the sorted effective candidates),
with at most one open conflict per fingerprint, and `source`, where the first
sighting came from (`communication`, `contact_attempt` or `customer_form`).
Conflicts recorded before this migration get their fingerprints in 0005."""

from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('customers', '0003_customer_merged_into'),
        ('orgs', '0006_review_settings'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='identityconflict',
            name='fingerprint',
            field=models.CharField(blank=True, max_length=64, null=True),
        ),
        migrations.AddField(
            model_name='identityconflict',
            name='source',
            field=models.CharField(blank=True, default='', max_length=24),
        ),
        migrations.AddConstraint(
            model_name='identityconflict',
            constraint=models.UniqueConstraint(condition=models.Q(('status', 'open')), fields=('org', 'fingerprint'), name='uniq_identityconflict_open_fingerprint'),
        ),
    ]
