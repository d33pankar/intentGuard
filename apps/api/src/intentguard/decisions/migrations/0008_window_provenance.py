"""What a windowed version applied and which job wrote it, what an input may be, and
`decisions_current` v4 (ADR-0035).

`decisions_decision.scored_communication_id` (uuid, null) names the communication whose
scoring job wrote the version, set from the job's locked row, so a version names it
whatever its inputs' timestamps say (stamped before the customer lock, they can cross
between two racing jobs); a human version copies it; null for a merge's re-fusion and
for every row before this migration, whose readers name the newest input as before.
A plain id, no foreign key: `decisions` sits above `communications`, and a
migration-level reference would tie the two apps' migrations together.
`fusion_method` (varchar(16), default '') records the fusion a windowed version applied
(`average` or `weighted`), never the policy's word for it; blank in window `default` and
on the windowed rows written before it. Both are `ADD COLUMN` (`... NULL` and
`... DEFAULT '' NOT NULL`), which writes no row version, so the append-only trigger never
fires. `ck_decision_fusion_method` holds the vocabulary, and
`ck_decisioninput_availability` an input's availability to
`domain.fusion.AVAILABILITIES` (`present`, `no_signal`, `unweighted`, `model_inactive`,
`opt_out`); every existing input reads `present`.

v4 ranks a pair's windows by `COALESCE(window_end, created_at)`, newest first, then as
v3 did (`created_at`, version, id): a `default` version ranks by when it was decided, so
a first windowed version for an older month no longer hides a newer `default` stop.
Inside a window the rule is v2's and v3's. With only `default` windows a pair has one
window, so v4 returns exactly v2's rows. Its columns are v3's, then the two new ones.

Reversed, the migration refuses while a windowed version exists (their applied fusion
and writer would be dropped); otherwise it creates v3 again, as `0007` wrote it, and
drops the checks and the columns."""

from django.db import migrations, models

DROP_VIEW = "DROP VIEW IF EXISTS decisions_current;"

# v3, exactly as `decisions/0007_windows` created it.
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

CREATE_VIEW_V4 = """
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
           w.window_end,
           w.scored_communication_id,
           w.fusion_method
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
                  s.window_end,
                  s.scored_communication_id,
                  s.fusion_method
             FROM (
                  SELECT DISTINCT ON (d.org_id, d.customer_id, d.campaign_id, d.window_id)
                         d.id, d.created_at, d.updated_at, d.window_id, d.version, d.status,
                         d.engine_resolution, d.to_stop, d.aggregate_score, d.reason,
                         d.campaign_id, d.customer_id, d.org_id, d.policy_id,
                         d.source, d.created_by_id, d.supersedes_id,
                         d.window_start, d.window_end,
                         d.scored_communication_id, d.fusion_method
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
              COALESCE(w.window_end, w.created_at) DESC,
              w.created_at DESC,
              w.version DESC,
              w.id DESC;
"""


def refuse_while_windowed(apps, schema_editor):  # type: ignore[no-untyped-def]
    windowed = apps.get_model("decisions", "Decision").objects.exclude(window_id="default")
    if count := windowed.count():
        raise RuntimeError(
            f"decisions_decision holds {count} windowed version(s); reversing "
            "0008_window_provenance would drop the fusion they applied and who wrote them"
        )


class Migration(migrations.Migration):
    dependencies = [("decisions", "0007_windows")]

    operations = [
        migrations.AddField(
            model_name="decision",
            name="scored_communication_id",
            field=models.UUIDField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="decision",
            name="fusion_method",
            field=models.CharField(blank=True, db_default="", default="", max_length=16),
        ),
        migrations.AddConstraint(
            model_name="decision",
            constraint=models.CheckConstraint(
                condition=models.Q(("fusion_method__in", ["", "average", "weighted"])),
                name="ck_decision_fusion_method",
            ),
        ),
        migrations.AddConstraint(
            model_name="decisioninput",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "availability__in",
                        ["present", "no_signal", "unweighted", "model_inactive", "opt_out"],
                    )
                ),
                name="ck_decisioninput_availability",
            ),
        ),
        migrations.RunSQL(DROP_VIEW + CREATE_VIEW_V4, reverse_sql=DROP_VIEW + CREATE_VIEW_V3),
        # Last forward (a no-op), so first on the way back.
        migrations.RunPython(migrations.RunPython.noop, reverse_code=refuse_while_windowed),
    ]
