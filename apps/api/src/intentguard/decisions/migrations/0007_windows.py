"""Windows (ADR-0035): a windowed decision's bounds, and `decisions_current` v3 with one
row per pair.

`decisions_decision.window_start` and `window_end` are added by `ADD COLUMN` with no
default (null), which writes no row version, so the append-only trigger never fires:
every existing version is in window `default`, which has no bounds.
`ck_decision_window_bounds` holds that shape: `default` without bounds, any other
window with both, in order. Adding a check reads the rows and writes none.

v3 keeps v2's rule inside a window (the highest version of each series, then the
newest across the merge group by `created_at`, version and id) and keeps, per
effective customer and campaign, the current version of the newest window: the latest
`window_end`, the window `default` (no bounds) last, then the newest. With only
`default` windows a pair has one window, so v3 returns exactly v2's rows. The columns
are v2's, in v2's order, then the two bounds. Built over base tables only, like v2.

Reversed, the migration refuses while a windowed version exists: v2 would show a
pair once per window, and dropping the bounds would lose what a rolling version read.
Otherwise it drops v3, creates v2 again (its SQL as `decisions/0005` wrote it), and
drops the check and the columns."""

from django.db import migrations, models

DROP_VIEW = "DROP VIEW IF EXISTS decisions_current;"

# v2, exactly as `decisions/0005_decision_provenance` created it.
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

# v3, in three steps. The innermost keeps the highest version of each series (customer,
# campaign, window); the middle one keys those rows by the effective customer and keeps
# the newest of each window across the merge group (v2); the outer one keeps, per pair,
# the newest window's. The organization leads every DISTINCT ON key, so the tenant and
# campaign filters every reader applies are pushed down.
CREATE_VIEW_V3 = """
CREATE VIEW decisions_current AS
    SELECT DISTINCT ON (w.org_id, w.customer_id, w.campaign_id)
           w.id,
           w.created_at,
           w.updated_at,
           w.window_id,
           w.version,
           w.status,
           w.engine_resolution,
           w.to_stop,
           w.aggregate_score,
           w.reason,
           w.campaign_id,
           w.customer_id,
           w.decided_customer_id,
           w.org_id,
           w.policy_id,
           w.source,
           w.created_by_id,
           w.supersedes_id,
           w.window_start,
           w.window_end
      FROM (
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
                  s.supersedes_id,
                  s.window_start,
                  s.window_end
             FROM (
                  SELECT DISTINCT ON (d.org_id, d.customer_id, d.campaign_id, d.window_id)
                         d.id, d.created_at, d.updated_at, d.window_id, d.version, d.status,
                         d.engine_resolution, d.to_stop, d.aggregate_score, d.reason,
                         d.campaign_id, d.customer_id, d.org_id, d.policy_id,
                         d.source, d.created_by_id, d.supersedes_id,
                         d.window_start, d.window_end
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
                     s.id DESC
           ) AS w
     ORDER BY w.org_id,
              w.customer_id,
              w.campaign_id,
              w.window_end DESC NULLS LAST,
              w.created_at DESC,
              w.version DESC,
              w.id DESC;
"""


def refuse_while_windowed(apps, schema_editor):  # type: ignore[no-untyped-def]
    windowed = apps.get_model("decisions", "Decision").objects.exclude(window_id="default")
    if count := windowed.count():
        raise RuntimeError(
            f"decisions_decision holds {count} windowed version(s); reversing "
            "0007_windows would show a pair once per window and drop their bounds"
        )


class Migration(migrations.Migration):
    # Its own app's alone: a test that takes `catalog` back keeps `decisions` at its head.
    dependencies = [("decisions", "0006_decisioninput_score_kind")]

    operations = [
        migrations.AddField(
            model_name="decision",
            name="window_end",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="decision",
            name="window_start",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddConstraint(
            model_name="decision",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("window_end__isnull", True),
                        ("window_id", "default"),
                        ("window_start__isnull", True),
                    ),
                    models.Q(
                        models.Q(("window_id", "default"), _negated=True),
                        ("window_end__isnull", False),
                        ("window_start__isnull", False),
                        ("window_start__lte", models.F("window_end")),
                    ),
                    _connector="OR",
                ),
                name="ck_decision_window_bounds",
            ),
        ),
        migrations.RunSQL(
            DROP_VIEW + CREATE_VIEW_V3, reverse_sql=DROP_VIEW + CREATE_VIEW_V2
        ),
        # Last forward (a no-op), so first on the way back.
        migrations.RunPython(migrations.RunPython.noop, reverse_code=refuse_while_windowed),
    ]
