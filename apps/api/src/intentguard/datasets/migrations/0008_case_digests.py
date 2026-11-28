"""A case's readings name what they read (slice 4.9, fix round 1): `texts_digest` on
annotations and adjudications, the SHA-256 of a case's texts as the reader was shown them
(`domain.cases.texts_digest`), blank for a communication's reading.
`ck_annotation_texts_digest` and `ck_adjudication_texts_digest` hold it blank or 64 hex
digits. Both tables are append-only: the columns are added by `ADD COLUMN ... DEFAULT`,
which writes no row version, so their triggers never fire, and every existing reading
reads blank. Reversed, the checks and the columns are dropped, refused while a reading
holds a digest: it is history the old schema cannot hold."""

from django.db import migrations, models


def refuse_to_drop_digests(apps, schema_editor):  # type: ignore[no-untyped-def]
    """Reversing would drop the digests readings recorded: refused while any exists."""
    for model in ("Annotation", "Adjudication"):
        held = apps.get_model("datasets", model).objects.exclude(texts_digest="").count()
        if held:
            raise RuntimeError(
                f"Reversing datasets/0008 would drop {held} datasets_{model.lower()} digest(s)"
            )


class Migration(migrations.Migration):
    dependencies = [("datasets", "0007_case_items")]

    operations = [
        migrations.AddField(
            model_name="adjudication",
            name="texts_digest",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="annotation",
            name="texts_digest",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddConstraint(
            model_name="adjudication",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("texts_digest", ""), ("texts_digest__regex", "^[0-9a-f]{64}$"), _connector="OR"
                ),
                name="ck_adjudication_texts_digest",
            ),
        ),
        migrations.AddConstraint(
            model_name="annotation",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("texts_digest", ""), ("texts_digest__regex", "^[0-9a-f]{64}$"), _connector="OR"
                ),
                name="ck_annotation_texts_digest",
            ),
        ),
        # Last, so that a reverse meets it first, before anything is undone.
        migrations.RunPython(migrations.RunPython.noop, refuse_to_drop_digests),
    ]
