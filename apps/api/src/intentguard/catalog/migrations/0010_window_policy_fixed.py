"""A campaign's window policy never changes, and a policy's channel weights are bounded
(ADR-0035).

`trg_campaign_window_policy_fixed` (`BEFORE UPDATE OF window_policy` on
`catalog_campaign`, for each row, calling `intentguard_campaign_window_policy_fixed()`)
refuses an UPDATE that changes `window_policy`: a campaign's decisions are numbered in
the windows its policy makes, and changing it would strand them (`campaigns_update`
never took it; the admin shows it read-only). Every other column of the row stays
writable.

`ck_policy_channel_weights_bounded` holds each channel weight to a number from 0 to
1e6 (`domain.fusion.WEIGHT_MAX`), which the API already refused past; fusion divides
the weights by the largest, so no total can overflow. A check reads the rows and writes
none, so the append-only trigger never fires.

Reversed, the trigger, its function and the check are dropped."""

import django.db.models.lookups
from django.db import migrations, models

import intentguard.core.db

FUNCTION = """
CREATE OR REPLACE FUNCTION intentguard_campaign_window_policy_fixed() RETURNS trigger AS $$
BEGIN
    IF NEW.window_policy IS DISTINCT FROM OLD.window_policy THEN
        RAISE EXCEPTION 'a campaign''s window policy is set at creation and never changes'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

TRIGGER = """
CREATE TRIGGER trg_campaign_window_policy_fixed
    BEFORE UPDATE OF window_policy ON catalog_campaign
    FOR EACH ROW EXECUTE FUNCTION intentguard_campaign_window_policy_fixed();
"""

OUT_OF_BOUNDS = '$.* ? (@.type() != "number" || @ < 0 || @ > 1000000)'


class Migration(migrations.Migration):
    dependencies = [("catalog", "0009_policy_fusion")]

    operations = [
        migrations.RunSQL(
            FUNCTION,
            reverse_sql="DROP FUNCTION IF EXISTS intentguard_campaign_window_policy_fixed();",
        ),
        migrations.RunSQL(
            TRIGGER,
            reverse_sql=(
                "DROP TRIGGER IF EXISTS trg_campaign_window_policy_fixed ON catalog_campaign;"
            ),
        ),
        migrations.AddConstraint(
            model_name="policy",
            constraint=models.CheckConstraint(
                condition=django.db.models.lookups.Exact(
                    intentguard.core.db.JsonbPathExists(
                        models.F("channel_weights"), models.Value(OUT_OF_BOUNDS)
                    ),
                    models.Value(False),
                ),
                name="ck_policy_channel_weights_bounded",
            ),
        ),
    ]
