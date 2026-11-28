"""Consent statement version 2 (ADR-0036, fix round 1): the statement now says what
masking does not detect and what a gateway host means, and a consent stands only under
the current statement (`orgs.selectors.consent_granted`). `statement_version`'s default
becomes 2, which Django applies, so the database is unchanged: no column, no row is
rewritten (the consent rows are append-only). Rows granted under version 1 stay as they
were; they no longer allow calls until an owner consents again."""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('orgs', '0009_llm'),
    ]

    operations = [
        migrations.AlterField(
            model_name='egressconsent',
            name='statement_version',
            field=models.PositiveIntegerField(default=2),
        ),
    ]
