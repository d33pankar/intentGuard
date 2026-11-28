"""Decisions and their inputs are history: forbid UPDATE and DELETE (ADR-0008)."""

from django.db import migrations

TRIGGERS = """
CREATE TRIGGER trg_decision_append_only
    BEFORE UPDATE OR DELETE ON decisions_decision
    FOR EACH ROW EXECUTE FUNCTION intentguard_forbid_change();
CREATE TRIGGER trg_decisioninput_append_only
    BEFORE UPDATE OR DELETE ON decisions_decisioninput
    FOR EACH ROW EXECUTE FUNCTION intentguard_forbid_change();
"""
REVERSE = """
DROP TRIGGER IF EXISTS trg_decision_append_only ON decisions_decision;
DROP TRIGGER IF EXISTS trg_decisioninput_append_only ON decisions_decisioninput;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("decisions", "0001_initial"),
        ("catalog", "0002_policy_append_only"),  # defines intentguard_forbid_change()
    ]

    operations = [migrations.RunSQL(TRIGGERS, reverse_sql=REVERSE)]
