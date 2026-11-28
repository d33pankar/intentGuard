"""Decision provenance and merge-aware current state (ADR-0017, ADR-0018).

Three steps: drop the `decisions_current` view (v1 depends on every column of
`decisions_decision`), add `source`, `created_by` and `supersedes` with the four
CHECKs, then create v2, which keys each row by the effective customer
(`COALESCE(merged_into_id, id)`) and names the row's own customer as
`decided_customer_id`. Adding columns and constraints issues no UPDATE, so the
append-only trigger does not fire, and every existing row satisfies the CHECKs.

Reversed, Django unapplies the operations in reverse order: refuse if a human
version exists (its provenance would be dropped), drop v2, remove the
constraints and fields, create v1 again from an explicit column list equal to
what its `SELECT *` expanded to.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

DROP_VIEW = "DROP VIEW IF EXISTS decisions_current;"

# v1 (decisions/0003): the highest version per customer, campaign and window.
CREATE_VIEW_V1 = """
CREATE VIEW decisions_current AS
    SELECT DISTINCT ON (customer_id, campaign_id, window_id)
           id, created_at, updated_at, window_id, version, status, engine_resolution,
           to_stop, aggregate_score, reason, campaign_id, customer_id, org_id, policy_id
      FROM decisions_decision
     ORDER BY customer_id, campaign_id, window_id, version DESC;
"""

# v2, in two steps. The inner query keeps the highest version of each series
# (customer, campaign, window): the row lock orders a series' writes, so the
# version number decides there, whatever the writers' clocks said. The outer
# query keys those rows by the effective customer and keeps the newest across a
# merge group by created_at, then version, then id. The organization leads both
# DISTINCT ON keys (a customer has one organization, so the rows are the same) so
# that the tenant and campaign filters every reader applies are pushed down.
CREATE_VIEW_V2 = """
CREATE VIEW decisions_current AS
    SELECT DISTINCT ON (
               s.org_id,
               COALESCE(c.merged_into_id, s.customer_id),
               s.campaign_id,
               s.window_id
           )
           s.id,
           s.created_at,
           s.updated_at,
           s.window_id,
           s.version,
           s.status,
           s.engine_resolution,
           s.to_stop,
           s.aggregate_score,
           s.reason,
           s.campaign_id,
           COALESCE(c.merged_into_id, s.customer_id) AS customer_id,
           s.customer_id AS decided_customer_id,
           s.org_id,
           s.policy_id,
           s.source,
           s.created_by_id,
           s.supersedes_id
      FROM (
           SELECT DISTINCT ON (d.org_id, d.customer_id, d.campaign_id, d.window_id)
                  d.id, d.created_at, d.updated_at, d.window_id, d.version, d.status,
                  d.engine_resolution, d.to_stop, d.aggregate_score, d.reason,
                  d.campaign_id, d.customer_id, d.org_id, d.policy_id,
                  d.source, d.created_by_id, d.supersedes_id
             FROM decisions_decision AS d
            ORDER BY d.org_id, d.customer_id, d.campaign_id, d.window_id, d.version DESC
           ) AS s
      JOIN customers_customer AS c ON c.id = s.customer_id
     ORDER BY s.org_id,
              COALESCE(c.merged_into_id, s.customer_id),
              s.campaign_id,
              s.window_id,
              s.created_at DESC,
              s.version DESC,
              s.id DESC;
"""


def refuse_to_drop_human_versions(apps, schema_editor):  # type: ignore[no-untyped-def]
    """The reverse would turn review and override versions into engine rows."""
    Decision = apps.get_model("decisions", "Decision")
    humans = Decision.objects.exclude(source="engine").count()
    if humans:
        raise RuntimeError(
            f"decisions_decision holds {humans} review or override version(s); reversing "
            "0005_decision_provenance would drop their source, author and superseded version"
        )


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0003_policy_fks_protect"),
        ("customers", "0003_customer_merged_into"),
        ("decisions", "0004_currentdecision_view_model"),
        ("orgs", "0005_organization_retention_days_and_more"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RunSQL(DROP_VIEW, reverse_sql=CREATE_VIEW_V1),
        migrations.AddField(
            model_name="decision",
            name="created_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="decision",
            name="source",
            field=models.CharField(db_default="engine", default="engine", max_length=16),
        ),
        migrations.AddField(
            model_name="decision",
            name="supersedes",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="decisions.decision",
            ),
        ),
        migrations.AddConstraint(
            model_name="decision",
            constraint=models.CheckConstraint(
                condition=models.Q(("source__in", ["engine", "review", "override"])),
                name="ck_decision_source",
            ),
        ),
        migrations.AddConstraint(
            model_name="decision",
            constraint=models.CheckConstraint(
                condition=models.Q(("status__in", ["DECIDED", "REQUIRES_REVIEW"])),
                name="ck_decision_status",
            ),
        ),
        migrations.AddConstraint(
            model_name="decision",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("created_by__isnull", True), ("source", "engine")),
                    models.Q(
                        models.Q(("source", "engine"), _negated=True),
                        ("supersedes__isnull", False),
                    ),
                    _connector="OR",
                ),
                name="ck_decision_provenance",
            ),
        ),
        migrations.AddConstraint(
            model_name="decision",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("engine_resolution__isnull", True),
                    ("engine_resolution__in", ["Interested", "Not interested"]),
                    _connector="OR",
                ),
                name="ck_decision_resolution_vocabulary",
            ),
        ),
        migrations.RunSQL(CREATE_VIEW_V2, reverse_sql=DROP_VIEW),
        # Last forward (a no-op), so first on the way back.
        migrations.RunPython(migrations.RunPython.noop, reverse_code=refuse_to_drop_human_versions),
    ]
