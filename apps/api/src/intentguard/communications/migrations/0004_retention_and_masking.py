"""Retention and masking (ADR-0024): the evidence text's new home beside the
communication, the purge's bookkeeping columns, the masking flag, and the evidence
column's new role (structure only, from schema 2). The column keeps its name and its
rows: schema-1 rows written before 2.8 still carry their quotes (09, question 13), so the
field is renamed in the model state only, with no DDL."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("communications", "0003_event_date_only")]

    operations = [
        migrations.AddField(
            model_name="communication",
            name="evidence_text",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name="communication",
            name="text_purged_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="communication",
            name="raw_object_pending_delete",
            field=models.CharField(blank=True, max_length=512),
        ),
        migrations.AddField(
            model_name="communication",
            name="masked",
            field=models.BooleanField(default=False),
        ),
        migrations.AddIndex(
            model_name="communication",
            index=models.Index(
                condition=models.Q(("text_purged_at__isnull", True)),
                fields=["org", "created_at", "id"],
                name="ix_comm_unpurged_by_age",
            ),
        ),
        migrations.AddIndex(
            model_name="communication",
            index=models.Index(
                condition=models.Q(("raw_object_pending_delete", ""), _negated=True),
                fields=["org"],
                name="ix_comm_parked_objects",
            ),
        ),
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.RenameField(
                    model_name="assessment", old_name="evidence", new_name="evidence_structure"
                ),
                migrations.AlterField(
                    model_name="assessment",
                    name="evidence_structure",
                    field=models.JSONField(blank=True, db_column="evidence", default=dict),
                ),
            ],
            database_operations=[],
        ),
    ]
