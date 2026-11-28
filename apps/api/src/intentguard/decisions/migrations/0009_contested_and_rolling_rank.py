"""`decisions_current` v5, the review code `verdict_contested`, and an index for the
decision a communication produced (ADR-0035).

v5 ranks a rolling version by `GREATEST(window_end, created_at)`: a rolling window ends
at the pair's newest event, which trails the clock, so on `window_end` alone a rolling
version written after a `default` stop lost to it. A monthly version keeps `window_end`
(a late October version written after a November `default` stop must not outrank it)
and a `default` one `created_at`. There is one rolling series, and its newest version
fuses every scored communication of its window, `default`-decided ones included. Inside
a window the rule is v2's; with only `default` windows v5 returns exactly v2's rows. Its
columns are v4's.

`ck_decisioninput_review_reason` gains `verdict_contested` (a person decided the window
and evidence that arrived since fuses to another outcome: the version goes back to
review). A check is replaced, which reads the rows and writes none.

`ix_decision_scored_comm` indexes `scored_communication_id` where it is set, so
`decision_for_communication` finds a job's versions without scanning the organization's.

Reversed, the migration refuses while an input carries `verdict_contested`; otherwise
it creates v4 again, as `0008` wrote it, restores the check and drops the index."""

from django.db import migrations, models

DROP_VIEW = "DROP VIEW IF EXISTS decisions_current;"

# v4, exactly as `decisions/0008_window_provenance` created it.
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

CREATE_VIEW_V5 = """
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
              CASE
                  WHEN w.window_id = 'rolling_30d' THEN GREATEST(w.window_end, w.created_at)
                  ELSE COALESCE(w.window_end, w.created_at)
              END DESC,
              w.created_at DESC,
              w.version DESC,
              w.id DESC;
"""

OLD_REASONS = ["", "calibration_missing", "calibration_missing_for_style"]
REASONS = [*OLD_REASONS, "verdict_contested"]


def refuse_while_contested(apps, schema_editor):  # type: ignore[no-untyped-def]
    contested = apps.get_model("decisions", "DecisionInput").objects.filter(
        review_reason="verdict_contested"
    )
    if count := contested.count():
        raise RuntimeError(
            f"{count} decision input(s) carry verdict_contested; reversing "
            "0009_contested_and_rolling_rank would leave them outside the vocabulary"
        )


class Migration(migrations.Migration):
    dependencies = [("decisions", "0008_window_provenance")]

    operations = [
        migrations.AddIndex(
            model_name="decision",
            index=models.Index(
                condition=models.Q(("scored_communication_id__isnull", False)),
                fields=["scored_communication_id"],
                name="ix_decision_scored_comm",
            ),
        ),
        migrations.RemoveConstraint(
            model_name="decisioninput", name="ck_decisioninput_review_reason"
        ),
        migrations.AddConstraint(
            model_name="decisioninput",
            constraint=models.CheckConstraint(
                condition=models.Q(("review_reason__in", REASONS)),
                name="ck_decisioninput_review_reason",
            ),
        ),
        migrations.RunSQL(DROP_VIEW + CREATE_VIEW_V5, reverse_sql=DROP_VIEW + CREATE_VIEW_V4),
        # Last forward (a no-op), so first on the way back.
        migrations.RunPython(migrations.RunPython.noop, reverse_code=refuse_while_contested),
    ]
