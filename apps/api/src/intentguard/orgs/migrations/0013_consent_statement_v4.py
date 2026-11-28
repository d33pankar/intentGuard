"""Consent statement version 4 (ADR-0036, slice 4.11): the statement now says that a past
period scored in bulk through a provider's batch interface is held by the provider until
its batch ends, and that the provider keeps the batch's results for its own retention
period (Anthropic's is 29 days). A consent stands only under the current statement
(`orgs.selectors.consent_granted`), so every owner consents again before a call goes out.
Like 0010 and 0011, `statement_version`'s default becomes the new version, which Django
applies: the database is unchanged, no column and no row is rewritten (the consent rows are
append-only). Rows granted under versions 1 to 3 stay as they were; they no longer allow
calls until an owner consents to the current statement."""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('orgs', '0012_providers_anthropic_google'),
    ]

    operations = [
        migrations.AlterField(
            model_name='egressconsent',
            name='statement_version',
            field=models.PositiveIntegerField(default=4),
        ),
    ]
