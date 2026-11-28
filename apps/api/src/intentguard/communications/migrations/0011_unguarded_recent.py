"""`ix_comm_unguarded_recent` (ADR-0035, slice 4.8, fix round 2): a partial index on
`communications_communication` (`created_at`, `id`) for the failures whose opt-out guard
could not run (`status = 'failed'` and `error` starting with the fixed code
`unguarded: `), read by the `close_windows` sweep's guard retry in keyset order, so a stop
the guard could not record is tried again instead of being lost. An index only: no row is
written. Reversed, it is dropped."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("communications", "0010_unscored_recent")]

    operations = [
        migrations.AddIndex(
            model_name="communication",
            index=models.Index(
                condition=models.Q(("error__startswith", "unguarded: "), ("status", "failed")),
                fields=["created_at", "id"],
                name="ix_comm_unguarded_recent",
            ),
        ),
    ]
