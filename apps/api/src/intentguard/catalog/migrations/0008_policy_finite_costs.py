"""A policy version's costs are finite (ADR-0033): `ck_policy_cost_false_stop` and
`ck_policy_cost_false_continue` hold each to 0 or more and under Infinity, and
`ck_policy_cost_review_finite` holds `cost_review` under Infinity (`ck_policy_cost_review`
of `0007` already holds it to 0 or more). In PostgreSQL NaN sorts above every number,
Infinity included, so `< 'Infinity'` refuses NaN as well; `>= 0` alone let both through.

The checks are constraints only: no row is written, so the append-only trigger never
fires. Every version the API wrote meets them (`PolicyIn` refuses numbers that are not
finite, and the service negative costs). Reversed, the constraints are dropped."""

from django.db import migrations, models
from django.db.models.functions import Cast

INFINITY = Cast(models.Value("Infinity"), output_field=models.FloatField())


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0007_policy_costs"),
    ]

    operations = [
        migrations.AddConstraint(
            model_name="policy",
            constraint=models.CheckConstraint(
                condition=models.Q(("cost_false_stop__gte", 0.0), ("cost_false_stop__lt", INFINITY)),
                name="ck_policy_cost_false_stop",
            ),
        ),
        migrations.AddConstraint(
            model_name="policy",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("cost_false_continue__gte", 0.0), ("cost_false_continue__lt", INFINITY)
                ),
                name="ck_policy_cost_false_continue",
            ),
        ),
        migrations.AddConstraint(
            model_name="policy",
            constraint=models.CheckConstraint(
                condition=models.Q(("cost_review__lt", INFINITY)),
                name="ck_policy_cost_review_finite",
            ),
        ),
    ]
