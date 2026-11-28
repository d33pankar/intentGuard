"""Case annotation and `multichannel` versions (slice 4.9, ADR-0029's addendum).

- `datasets_annotationtask.kind` and `datasets_annotationitem.kind` take `case`: an item
  of kind `case` names a customer, a campaign and a window (`window_id` with its
  bounds) and no communication, so `communication_id` becomes nullable;
  `ck_annotationitem_kind_shape` ties each kind to its columns, and
  `uniq_annotationitem_task_case` holds a case once per task.
- The scenario checks of annotations and adjudications also take `wts-multichannel`'s
  scenarios (a case's), and `datasets_dataset.case_label_rule` names a multichannel
  dataset's case label rule.
- `datasets_datasetitem` gains `case_label` and `order` (a case's text: its case's label
  and its place in the case), and `ck_datasetitem_label` lets a case's text have no
  label of its own.

Every new column of an append-only table (`datasets_datasetitem`, `datasets_annotation`,
`datasets_adjudication` take only checks) is `ADD COLUMN ... DEFAULT`, which writes no
row version, so the append-only triggers never fire; a check reads rows and writes
none. Reversed, the columns and checks go back to 0006's, which is refused while a case
item, or a dataset item with a case label, exists: they are history the old schema
cannot hold."""

import django.db.models.deletion
from django.db import migrations, models


def refuse_to_drop_cases(apps, schema_editor):  # type: ignore[no-untyped-def]
    """Reversing would drop case items, their annotations' scenarios and multichannel
    items, which are history (ADR-0029): refused while any exists."""
    held = {
        "datasets_annotationitem (case)": apps.get_model("datasets", "AnnotationItem")
        .objects.filter(kind="case")
        .count(),
        "datasets_annotationtask (case)": apps.get_model("datasets", "AnnotationTask")
        .objects.filter(kind="case")
        .count(),
        "datasets_datasetitem (case)": apps.get_model("datasets", "DatasetItem")
        .objects.exclude(case_label="")
        .count(),
        "datasets_dataset (case rule)": apps.get_model("datasets", "Dataset")
        .objects.exclude(case_label_rule="")
        .count(),
    }
    if any(held.values()):
        rows = ", ".join(f"{table} {count}" for table, count in held.items() if count)
        raise RuntimeError(f"Reversing datasets/0007 would drop history: {rows}")


class Migration(migrations.Migration):
    # Only what it needs: its own chain (which already reaches catalog's campaigns,
    # communications and organizations) and the customers table its new foreign key
    # names. A dependency on another app's newest migration would break the plans of the
    # tests that migrate that app back and forth.
    dependencies = [
        ("datasets", "0006_labeledexample_case_key"),
        ("customers", "0001_initial"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="adjudication",
            name="ck_adjudication_scenario",
        ),
        migrations.RemoveConstraint(
            model_name="annotation",
            name="ck_annotation_scenario",
        ),
        migrations.RemoveConstraint(
            model_name="annotationitem",
            name="ck_annotationitem_kind",
        ),
        migrations.RemoveConstraint(
            model_name="datasetitem",
            name="ck_datasetitem_label",
        ),
        migrations.AddField(
            model_name="annotationitem",
            name="campaign",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="catalog.campaign",
            ),
        ),
        migrations.AddField(
            model_name="annotationitem",
            name="customer",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="customers.customer",
            ),
        ),
        migrations.AddField(
            model_name="annotationitem",
            name="window_end",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="annotationitem",
            name="window_id",
            field=models.CharField(blank=True, default="", max_length=32),
        ),
        migrations.AddField(
            model_name="annotationitem",
            name="window_start",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="annotationtask",
            name="kind",
            field=models.CharField(default="communication", max_length=16),
        ),
        migrations.AddField(
            model_name="dataset",
            name="case_label_rule",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="datasetitem",
            name="case_label",
            field=models.CharField(blank=True, default="", max_length=16),
        ),
        migrations.AddField(
            model_name="datasetitem",
            name="order",
            field=models.PositiveSmallIntegerField(default=0),
        ),
        migrations.AlterField(
            model_name="annotationitem",
            name="communication",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="communications.communication",
            ),
        ),
        migrations.AddIndex(
            model_name="annotationitem",
            index=models.Index(
                condition=models.Q(("kind", "case")),
                fields=["campaign", "customer"],
                name="ix_annotationitem_case",
            ),
        ),
        migrations.AddConstraint(
            model_name="adjudication",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "scenario__in",
                        [
                            "",
                            "clear_interest",
                            "explicit_rejection",
                            "polite_deflection",
                            "not_now",
                            "contradictory",
                            "varied_style",
                            "opt_out",
                            "thin_reply",
                            "all_warm",
                            "one_commits",
                            "all_closed",
                            "polite_then_refusal",
                            "opt_out_one_channel",
                            "all_vague",
                            "commit_and_refuse",
                            "thin_mixed",
                        ],
                    )
                ),
                name="ck_adjudication_scenario",
            ),
        ),
        migrations.AddConstraint(
            model_name="annotation",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "scenario__in",
                        [
                            "",
                            "clear_interest",
                            "explicit_rejection",
                            "polite_deflection",
                            "not_now",
                            "contradictory",
                            "varied_style",
                            "opt_out",
                            "thin_reply",
                            "all_warm",
                            "one_commits",
                            "all_closed",
                            "polite_then_refusal",
                            "opt_out_one_channel",
                            "all_vague",
                            "commit_and_refuse",
                            "thin_mixed",
                        ],
                    )
                ),
                name="ck_annotation_scenario",
            ),
        ),
        migrations.AddConstraint(
            model_name="annotationitem",
            constraint=models.CheckConstraint(
                condition=models.Q(("kind__in", ["communication", "case"])),
                name="ck_annotationitem_kind",
            ),
        ),
        migrations.AddConstraint(
            model_name="annotationitem",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("campaign__isnull", True),
                        ("communication__isnull", False),
                        ("customer__isnull", True),
                        ("kind", "communication"),
                        ("window_end__isnull", True),
                        ("window_id", ""),
                        ("window_start__isnull", True),
                    ),
                    models.Q(
                        ("campaign__isnull", False),
                        ("communication__isnull", True),
                        ("customer__isnull", False),
                        ("kind", "case"),
                        ("window_end__isnull", False),
                        ("window_start__isnull", False),
                        ("window_start__lte", models.F("window_end")),
                        models.Q(("window_id__in", ["", "default"]), _negated=True),
                    ),
                    _connector="OR",
                ),
                name="ck_annotationitem_kind_shape",
            ),
        ),
        migrations.AddConstraint(
            model_name="annotationitem",
            constraint=models.UniqueConstraint(
                condition=models.Q(("kind", "case")),
                fields=("task", "customer", "campaign", "window_id", "window_end"),
                name="uniq_annotationitem_task_case",
            ),
        ),
        migrations.AddConstraint(
            model_name="annotationtask",
            constraint=models.CheckConstraint(
                condition=models.Q(("kind__in", ["communication", "case"])),
                name="ck_annotationtask_kind",
            ),
        ),
        migrations.AddConstraint(
            model_name="dataset",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("task", "multichannel"), ("case_label_rule", ""), _connector="OR"
                ),
                name="ck_dataset_case_label_rule",
            ),
        ),
        migrations.AddConstraint(
            model_name="datasetitem",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("label__in", ["INTERESTED", "UNCERTAIN", "DISENGAGED"]),
                    models.Q(("label", ""), models.Q(("case_key", ""), _negated=True)),
                    _connector="OR",
                ),
                name="ck_datasetitem_label",
            ),
        ),
        migrations.AddConstraint(
            model_name="datasetitem",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("case_label", ""),
                    models.Q(
                        ("case_label__in", ["INTERESTED", "UNCERTAIN", "DISENGAGED"]),
                        models.Q(("case_key", ""), _negated=True),
                    ),
                    _connector="OR",
                ),
                name="ck_datasetitem_case_label",
            ),
        ),
        # Last, so that a reverse meets it first, before anything is undone.
        migrations.RunPython(migrations.RunPython.noop, refuse_to_drop_cases),
    ]
