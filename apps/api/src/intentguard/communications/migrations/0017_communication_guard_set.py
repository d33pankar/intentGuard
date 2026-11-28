"""The guard set a communication is read with (ADR-0037): `communications_communication.
guard_set`, `v1` or `v2`, settled at ingest and written once.

Ingest names the set the communication is routed by, as it names `requested_model_version`,
and every later reader (the scoring job, a shadow job, the guard retry, a provider batch)
uses that name instead of its own process's `GUARD_SET`: a rollout in which the api and a
worker disagree then decides each communication by the set that routed it, so no Hindi
opt-out routed as guard-decided is sent to a provider by a worker whose set does not know it.

The column is added by `ADD COLUMN ... DEFAULT 'v1'` (NOT NULL, a database default): every
communication before this slice was read by the English rules, which is what `v1` is, and no
row is rewritten. There is no CHECK on the name: a later guard set needs no migration.

Reversed, the migration refuses while a communication names another set than `v1`: dropping
the column would send it back to whatever set a process is configured with."""

from django.db import migrations, models


def refuse_while_used(apps, schema_editor):  # type: ignore[no-untyped-def]
    used = apps.get_model("communications", "Communication").objects.exclude(guard_set="v1")
    if count := used.count():
        raise RuntimeError(
            f"{count} communication(s) were settled with another guard set than v1; "
            "reversing would lose which"
        )


class Migration(migrations.Migration):
    dependencies = [
        ("communications", "0016_assessment_guard_set"),
    ]

    operations = [
        migrations.AddField(
            model_name="communication",
            name="guard_set",
            field=models.CharField(db_default="v1", default="v1", max_length=16),
        ),
        # Last forward (a no-op), so first on the way back: nothing is dropped while a
        # communication names another set.
        migrations.RunPython(migrations.RunPython.noop, reverse_code=refuse_while_used),
    ]
