"""Case items are served blind (slice 4.9, fix round 2).

- `datasets_annotationitem.added_by`: who added a case. They added it from a decision's
  page, where they read the model's score, outcome and reasons, so they never annotate
  it (409 `adder_not_blind`); `next` skips it for them.
- `datasets_annotationitem.order_key`: a case's place in the served order, an HMAC
  (SHA-256) keyed by a key derived from `SECRET_KEY` with a fixed purpose label, over
  the task's id and the case (`services.cases.order_key`): nobody outside the server can
  recompute it from the ids a member may read, as anyone could the public seed's hash.
  The API shows a case's `position` as its rank in that order.
- `ck_annotationitem_case_order` holds a case to both and a communication's item to
  neither; `ix_annotationitem_case_order` serves a case task in its order.

Case items already written (a stack that applied 0007) take the task's creator as their
adder, the one member who could have added them for sure being the one who made the task,
and their key, in this migration: the items table is mutable. Reversed, the checks and
columns go, refused while a case item exists: who added it is history."""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

ORDER_KEY_SALT = "intentguard.datasets.case_order"  # `services.cases.ORDER_KEY_SALT`


def backfill_cases(apps, schema_editor):  # type: ignore[no-untyped-def]
    """Every case item written before this migration: its adder (the task's creator)
    and its order key, as `services.cases` computes them."""
    from django.utils.crypto import salted_hmac

    items = apps.get_model("datasets", "AnnotationItem")
    for item in items.objects.filter(kind="case").select_related("task"):
        case = (
            f"{item.customer_id}/{item.campaign_id}/{item.window_id}/{item.window_end.isoformat()}"
        )
        item.order_key = salted_hmac(
            ORDER_KEY_SALT, f"{item.task_id}:{case}", algorithm="sha256"
        ).hexdigest()
        item.added_by_id = item.task.created_by_id
        item.save(update_fields=["order_key", "added_by"])


def refuse_to_drop_adders(apps, schema_editor):  # type: ignore[no-untyped-def]
    """Who added a case is history: the reverse is refused while a case item exists."""
    held = apps.get_model("datasets", "AnnotationItem").objects.filter(kind="case").count()
    if held:
        raise RuntimeError(f"Reversing datasets/0009 would drop {held} case item adder(s)")


class Migration(migrations.Migration):
    dependencies = [
        ("datasets", "0008_case_digests"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="annotationitem",
            name="added_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="annotationitem",
            name="order_key",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.RunPython(backfill_cases, migrations.RunPython.noop),
        migrations.AddIndex(
            model_name="annotationitem",
            index=models.Index(
                condition=models.Q(("kind", "case")),
                fields=["task", "order_key"],
                name="ix_annotationitem_case_order",
            ),
        ),
        migrations.AddConstraint(
            model_name="annotationitem",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("added_by__isnull", True), ("kind", "communication"), ("order_key", "")
                    ),
                    models.Q(
                        ("added_by__isnull", False),
                        ("kind", "case"),
                        ("order_key__regex", "^[0-9a-f]{64}$"),
                    ),
                    _connector="OR",
                ),
                name="ck_annotationitem_case_order",
            ),
        ),
        # Last, so that a reverse meets it first, before anything is undone.
        migrations.RunPython(migrations.RunPython.noop, refuse_to_drop_adders),
    ]
