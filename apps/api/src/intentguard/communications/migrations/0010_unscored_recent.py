"""`ix_comm_unscored_recent` (ADR-0035, slice 4.8): a partial index on
`communications_communication` (`created_at`, `id`) where the status is `failed` or
`skipped`, read by the `close_windows` sweep's backstop, which adopts a windowed
campaign's recent communication that will not be scored when its window has neither a
version nor a pending row. Partial, so it holds those rows only. An index only: no row is
written. Reversed, it is dropped."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("communications", "0009_shadow")]

    operations = [
        migrations.AddIndex(
            model_name="communication",
            index=models.Index(
                condition=models.Q(("status__in", ["failed", "skipped"])),
                fields=["created_at", "id"],
                name="ix_comm_unscored_recent",
            ),
        ),
    ]
