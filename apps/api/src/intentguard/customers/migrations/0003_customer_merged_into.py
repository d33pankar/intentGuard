"""Customer merge by redirection (ADR-0017): `merged_into` and `merged_at`, with
the checks that a customer never points at itself and that the two travel
together. No merge service exists before slice 2.6; slice 2.2 adds the columns
so that `decisions_current` v2 can follow them."""


import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('customers', '0002_phone_identifiers_e164'),
        ('orgs', '0005_organization_retention_days_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='customer',
            name='merged_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='customer',
            name='merged_into',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='merged_customers', to='customers.customer'),
        ),
        migrations.AddConstraint(
            model_name='customer',
            constraint=models.CheckConstraint(condition=models.Q(('merged_into__isnull', True), models.Q(('merged_into', models.F('id')), _negated=True), _connector='OR'), name='ck_customer_not_merged_into_self'),
        ),
        migrations.AddConstraint(
            model_name='customer',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('merged_at__isnull', True), ('merged_into__isnull', True)), models.Q(('merged_at__isnull', False), ('merged_into__isnull', False)), _connector='OR'), name='ck_customer_merged_at_with_merged_into'),
        ),
    ]
