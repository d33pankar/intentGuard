"""Current state is a view (ADR-0008): the latest decision version per
(customer, campaign, window). Read through the unmanaged `CurrentDecision` model."""

from django.db import migrations

CREATE_VIEW = """
CREATE VIEW decisions_current AS
    SELECT DISTINCT ON (customer_id, campaign_id, window_id) *
    FROM decisions_decision
    ORDER BY customer_id, campaign_id, window_id, version DESC;
"""


class Migration(migrations.Migration):
    dependencies = [("decisions", "0002_decision_append_only")]

    operations = [
        migrations.RunSQL(CREATE_VIEW, reverse_sql="DROP VIEW IF EXISTS decisions_current;"),
    ]
