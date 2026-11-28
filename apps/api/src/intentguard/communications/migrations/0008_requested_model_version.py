"""The model version settled at ingest (ADR-0030): `requested_model_version`, which the
worker scores with exactly, failing the job when it is no longer active.

Added by `ADD COLUMN ... NULL`, with no backfill: a communication ingested before keeps
null and resolves its model's name (`requested_model`) when it is scored, as before.
The reverse would drop the version a call still to be scored (pending, or failed and
retried later) was settled on, so that it would score with whatever its name means
then: it is refused while such a call holds one."""

import django.db.models.deletion
from django.db import migrations, models

STILL_TO_SCORE = ("pending", "failed")


def refuse_to_drop_pins(apps, schema_editor):  # type: ignore[no-untyped-def]
    """The reverse goes ahead only when no call still to be scored holds a version."""
    Communication = apps.get_model("communications", "Communication")
    waiting = Communication.objects.filter(
        requested_model_version__isnull=False, status__in=STILL_TO_SCORE
    ).count()
    if waiting:
        msg = (
            f"{waiting} communication(s) still to be scored (pending or failed) hold the "
            "model version settled at ingest, which the reverse would drop: score them first"
        )
        raise RuntimeError(msg)


class Migration(migrations.Migration):
    dependencies = [
        ("communications", "0007_communication_origin"),
        ("modelregistry", "0005_promotions"),
    ]

    operations = [
        migrations.AddField(
            model_name="communication",
            name="requested_model_version",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="modelregistry.modelversion",
            ),
        ),
        # Reversed first: the refusal runs before the column is dropped.
        migrations.RunPython(migrations.RunPython.noop, refuse_to_drop_pins),
    ]
