"""A policy's learned block names its schema as a number (slice 4.9, ADR-0035):
`ck_policy_learned_shape` (`catalog/0013`) read `config->'learned'->>'schema' = '1'`,
which the string `"1"` passes too. The check is replaced by one that also holds
`jsonb_typeof(config->'learned'->'schema')` to `'number'` (`COALESCE` makes a missing one
a refusal). A check is replaced, which reads the rows and writes none; the migration
first counts the versions that would break it and refuses with the count (none exists:
the service has always required an int schema). Reversed, `0013`'s check comes back."""

import django.db.models.fields.json
import django.db.models.functions
import django.db.models.lookups
from django.db import migrations, models

import intentguard.core.db


def refuse_if_any_breaks_it(apps, schema_editor):  # type: ignore[no-untyped-def]
    policies = apps.get_model("catalog", "Policy").objects.filter(config__has_key="learned")
    broken = sum(
        1
        for config in policies.values_list("config", flat=True).iterator()
        if not (
            isinstance(config["learned"], dict)
            and type(config["learned"].get("schema")) is int
            and config["learned"]["schema"] == 1
        )
    )
    if broken:
        raise RuntimeError(f"{broken} policy version(s) hold a learned block of another shape")


def _learned() -> django.db.models.fields.json.KeyTransform:
    return django.db.models.fields.json.KeyTransform("learned", "config")


def _text(expression: models.Expression) -> django.db.models.functions.Coalesce:
    return django.db.models.functions.Coalesce(
        expression, models.Value(""), output_field=models.TextField()
    )


def _shape() -> models.CheckConstraint:
    """An object, its schema a JSON number whose text is `1`."""
    schema = django.db.models.fields.json.KeyTransform("schema", _learned())
    return models.CheckConstraint(
        condition=models.Q(
            models.Q(("config__has_key", "learned"), _negated=True),
            models.Q(
                django.db.models.lookups.Exact(
                    intentguard.core.db.JsonbTypeof(_learned()), models.Value("object")
                ),
                django.db.models.lookups.Exact(
                    _text(intentguard.core.db.JsonbTypeof(schema)), models.Value("number")
                ),
                django.db.models.lookups.Exact(
                    _text(django.db.models.fields.json.KeyTextTransform("schema", _learned())),
                    models.Value("1"),
                ),
            ),
            _connector="OR",
        ),
        name="ck_policy_learned_shape",
    )


class Migration(migrations.Migration):
    dependencies = [("catalog", "0013_policy_learned_shape")]

    operations = [
        migrations.RunPython(refuse_if_any_breaks_it, reverse_code=migrations.RunPython.noop),
        migrations.RemoveConstraint(model_name="policy", name="ck_policy_learned_shape"),
        migrations.AddConstraint(model_name="policy", constraint=_shape()),
    ]
