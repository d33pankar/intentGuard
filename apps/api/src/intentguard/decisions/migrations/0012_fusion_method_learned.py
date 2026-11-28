"""`decisions_decision.fusion_method` may say `learned` (slice 4.9, ADR-0035): a windowed
version decided by a policy's learned fusion records it. `ck_decision_fusion_method` is
replaced, which reads the rows and writes none: every existing version complies. Reversed,
the migration refuses while a version says `learned`, and `0008`'s check comes back."""

from django.db import migrations, models

AFTER = ["", "average", "weighted", "learned"]


def refuse_while_used(apps, schema_editor):  # type: ignore[no-untyped-def]
    learned = apps.get_model("decisions", "Decision").objects.filter(fusion_method="learned")
    if count := learned.count():
        raise RuntimeError(f"{count} decision version(s) say learned; reversing would refuse them")


def _check(methods: list[str]) -> models.CheckConstraint:
    return models.CheckConstraint(
        condition=models.Q(("fusion_method__in", methods)), name="ck_decision_fusion_method"
    )


class Migration(migrations.Migration):
    dependencies = [("decisions", "0011_decision_review_reason")]

    # Reversed, the refusal runs first: before `0008`'s check would meet a `learned` row.
    operations = [
        migrations.RemoveConstraint(model_name="decision", name="ck_decision_fusion_method"),
        migrations.AddConstraint(model_name="decision", constraint=_check(AFTER)),
        migrations.RunPython(migrations.RunPython.noop, reverse_code=refuse_while_used),
    ]
