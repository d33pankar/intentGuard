"""Consent statement version 3 (ADR-0036, fix round 2): the statement now says plainly that
masking is best-effort, which forms of phones, emails and codes it reads, and that names,
addresses and any other identifier are not detected. A consent stands only under the
current statement (`orgs.selectors.consent_granted`), so owners consent again. Like 0010,
`statement_version`'s default becomes the new version, which Django applies: the database
is unchanged, no column and no row is rewritten (the consent rows are append-only). Rows
granted under versions 1 and 2 stay as they were; they no longer allow calls until an owner
consents to the current statement."""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('orgs', '0010_consent_statement_v2'),
    ]

    operations = [
        migrations.AlterField(
            model_name='egressconsent',
            name='statement_version',
            field=models.PositiveIntegerField(default=3),
        ),
    ]
