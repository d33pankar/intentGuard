"""A policy's learned fusion numbers have their shape (slice 4.9, ADR-0035):
`ck_policy_learned_shape` holds `config.learned`, when a version carries it, to an object
of schema 1 (`jsonb_typeof(config->'learned') = 'object'` and
`COALESCE(config->'learned'->>'schema', '') = '1'`); the service checks the rest
(`domain.fusion.learned_problem`). `->>` reads a missing key as null, so the check never
raises on a row, and `COALESCE` makes a missing schema a refusal rather than a null the
check would let through. A check is added, which reads
the rows and writes none; the migration first counts the versions that would break it
and refuses with the count (none exists: the service has held the block since it was
introduced). Reversed, the check is dropped."""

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


class Migration(migrations.Migration):
    dependencies = [("catalog", "0012_policy_readiness")]

    operations = [
        migrations.RunPython(refuse_if_any_breaks_it, reverse_code=migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="policy",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("config__has_key", "learned"), _negated=True),
                    models.Q(
                        django.db.models.lookups.Exact(
                            intentguard.core.db.JsonbTypeof(_learned()), models.Value("object")
                        ),
                        django.db.models.lookups.Exact(
                            django.db.models.functions.Coalesce(
                                django.db.models.fields.json.KeyTextTransform("schema", _learned()),
                                models.Value(""),
                                output_field=models.TextField(),
                            ),
                            models.Value("1"),
                        ),
                    ),
                    _connector="OR",
                ),
                name="ck_policy_learned_shape",
            ),
        ),
    ]
