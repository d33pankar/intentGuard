"""Two more LLM providers, Anthropic and Google (ADR-0036, slice 4.11): `provider` of a
credential and of a consent may now be `anthropic` or `google` beside `openai_compatible`.

Only the two CHECKs and the field's choices change: no column is added and no row is
rewritten (a consent is append-only; the constraint is dropped and added again, which reads
the rows and refuses none of them). Reversed, the CHECKs return to the one provider, and
the database refuses the reversal while a credential or a consent names another."""

from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('orgs', '0011_consent_statement_v3'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='egressconsent',
            name='ck_egressconsent_provider',
        ),
        migrations.RemoveConstraint(
            model_name='providercredential',
            name='ck_providercredential_provider',
        ),
        migrations.AlterField(
            model_name='egressconsent',
            name='provider',
            field=models.CharField(choices=[('openai_compatible', 'OpenAI-compatible'), ('anthropic', 'Anthropic'), ('google', 'Google')], max_length=32),
        ),
        migrations.AlterField(
            model_name='providercredential',
            name='provider',
            field=models.CharField(choices=[('openai_compatible', 'OpenAI-compatible'), ('anthropic', 'Anthropic'), ('google', 'Google')], max_length=32),
        ),
        migrations.AddConstraint(
            model_name='egressconsent',
            constraint=models.CheckConstraint(condition=models.Q(('provider__in', ['openai_compatible', 'anthropic', 'google'])), name='ck_egressconsent_provider'),
        ),
        migrations.AddConstraint(
            model_name='providercredential',
            constraint=models.CheckConstraint(condition=models.Q(('provider__in', ['openai_compatible', 'anthropic', 'google'])), name='ck_providercredential_provider'),
        ),
    ]
