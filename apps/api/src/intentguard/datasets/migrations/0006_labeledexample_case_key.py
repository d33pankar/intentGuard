"""A labelled example's case key goes with its scope (ADR-0035):
`ck_labeledexample_case_key` holds a `case` example to a non-empty `case_key` (the case
its verdict labels) and every other example to none. A check reads the rows and writes
none, so the append-only trigger never fires; every existing example complies (the
review service has written `case` examples with their key since slice 4.7). Reversed,
the check is dropped."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("datasets", "0005_annotation_append_only")]

    operations = [
        migrations.AddConstraint(
            model_name="labeledexample",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("scope", "case"), models.Q(("case_key", ""), _negated=True)),
                    models.Q(models.Q(("scope", "case"), _negated=True), ("case_key", "")),
                    _connector="OR",
                ),
                name="ck_labeledexample_case_key",
            ),
        ),
    ]
