"""A policy's channel weights are checked strictly and floored (ADR-0035):
`ck_policy_channel_weights_bounded` now uses a `strict` jsonpath (a lax one unwraps
arrays, so `{"call": [5]}` passed) and holds each weight to 0 or a number from 1e-6 to
1e6 (`domain.fusion.WEIGHT_MIN`, `WEIGHT_MAX`), so no ratio of two weights underflows.
A check is replaced, which reads the rows and writes none; every existing version
complies (the API refused past the bounds). Reversed, `0010`'s check comes back."""

import django.db.models.lookups
from django.db import migrations, models

import intentguard.core.db

LAX = '$.* ? (@.type() != "number" || @ < 0 || @ > 1000000)'
STRICT = 'strict $.* ? (@.type() != "number" || @ < 0 || @ > 1000000 || (@ > 0 && @ < 0.000001))'


def _bounded(path: str) -> models.CheckConstraint:
    return models.CheckConstraint(
        condition=django.db.models.lookups.Exact(
            intentguard.core.db.JsonbPathExists(models.F("channel_weights"), models.Value(path)),
            models.Value(False),
        ),
        name="ck_policy_channel_weights_bounded",
    )


class Migration(migrations.Migration):
    dependencies = [("catalog", "0010_window_policy_fixed")]

    operations = [
        migrations.RemoveConstraint(model_name="policy", name="ck_policy_channel_weights_bounded"),
        migrations.AddConstraint(model_name="policy", constraint=_bounded(STRICT)),
    ]
