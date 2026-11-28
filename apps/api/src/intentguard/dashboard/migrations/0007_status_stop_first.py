"""`customer_campaign_status`: a standing stop outranks a window that waits (ADR-0035,
slice 4.8, fix round 1). A pair whose current decision stops (`to_stop`) reads
`not_interested` with its resolution even while a later window waits for more channels:
the precedence is `needs_review`, then the stop, then `awaiting_decision`, so a stop is
never hidden for as long as a cutoff (up to 720 hours). Everything else is `0006`'s, its
columns too. Reversed, it creates `0006`'s view again, as `0006` wrote it."""

from django.db import migrations

DROP_VIEW = "DROP VIEW IF EXISTS customer_campaign_status;"

# `0006`'s view, exactly as it created it.
CREATE_VIEW_0006 = """
CREATE VIEW customer_campaign_status AS
WITH attempts AS NOT MATERIALIZED (
    SELECT a.org_id,
           COALESCE(c.merged_into_id, a.customer_id) AS customer_id,
           a.campaign_id,
           count(*) AS attempts_total,
           count(*) FILTER (WHERE a.outcome = 'connected') AS attempts_successful,
           count(*) FILTER (WHERE a.outcome <> 'connected') AS attempts_failed,
           min(a.occurred_at) FILTER (WHERE a.outcome = 'connected') AS first_contacted_at,
           max(a.occurred_at) FILTER (WHERE a.outcome = 'connected') AS last_contacted_at,
           min(a.occurred_at) AS first_attempt_at,
           max(a.occurred_at) AS last_attempt_at,
           (array_agg(a.outcome ORDER BY a.occurred_at DESC, a.event_id DESC))[1]::varchar(16)
               AS last_outcome
      FROM contacts_contactattempt AS a
      JOIN customers_customer AS c ON c.id = a.customer_id AND c.org_id = a.org_id
     GROUP BY a.org_id, COALESCE(c.merged_into_id, a.customer_id), a.campaign_id
),
communications AS NOT MATERIALIZED (
    SELECT m.org_id,
           COALESCE(c.merged_into_id, m.customer_id) AS customer_id,
           m.campaign_id,
           count(*) AS communications_total,
           min(m.event_time) AS first_communication_at,
           max(m.event_time) AS last_communication_at,
           (array_agg(m.status ORDER BY m.event_time DESC, m.id DESC))[1]::varchar(16)
               AS last_communication_status
      FROM communications_communication AS m
      JOIN customers_customer AS c ON c.id = m.customer_id AND c.org_id = m.org_id
     GROUP BY m.org_id, COALESCE(c.merged_into_id, m.customer_id), m.campaign_id
),
pairs AS NOT MATERIALIZED (
    SELECT org_id, customer_id, campaign_id FROM attempts
    UNION
    SELECT org_id, customer_id, campaign_id FROM communications
),
current_decision AS NOT MATERIALIZED (
    SELECT DISTINCT ON (w.org_id, w.customer_id, w.campaign_id)
           w.id,
           w.created_at,
           w.version,
           w.status,
           w.engine_resolution,
           w.to_stop,
           w.aggregate_score,
           w.source,
           w.campaign_id,
           w.org_id,
           w.customer_id,
           CASE
               WHEN w.window_id = 'rolling_30d' THEN GREATEST(w.window_end, w.created_at)
               ELSE COALESCE(w.window_end, w.created_at)
           END AS rank_at
      FROM (
           SELECT DISTINCT ON (
                      s.org_id,
                      COALESCE(c.merged_into_id, s.customer_id),
                      s.campaign_id,
                      s.window_id
                  )
                  s.id,
                  s.created_at,
                  s.version,
                  s.status,
                  s.engine_resolution,
                  s.to_stop,
                  s.aggregate_score,
                  s.source,
                  s.campaign_id,
                  s.org_id,
                  COALESCE(c.merged_into_id, s.customer_id) AS customer_id,
                  s.window_id,
                  s.window_end
             FROM (
                  SELECT DISTINCT ON (d.org_id, d.customer_id, d.campaign_id, d.window_id)
                         d.id, d.created_at, d.version, d.status, d.engine_resolution,
                         d.to_stop, d.aggregate_score, d.source, d.campaign_id,
                         d.customer_id, d.org_id, d.window_id, d.window_end
                    FROM decisions_decision AS d
                   ORDER BY d.org_id, d.customer_id, d.campaign_id, d.window_id, d.version DESC
                  ) AS s
             JOIN customers_customer AS c ON c.id = s.customer_id AND c.org_id = s.org_id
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
              w.id DESC
),
waiting AS NOT MATERIALIZED (
    SELECT p.org_id,
           COALESCE(c.merged_into_id, p.customer_id) AS customer_id,
           p.campaign_id,
           CASE
               WHEN p.window_id = 'rolling_30d' THEN GREATEST(p.window_end, p.created_at)
               ELSE p.window_end
           END AS rank_at
      FROM decisions_pendingwindow AS p
      JOIN customers_customer AS c ON c.id = p.customer_id AND c.org_id = p.org_id
),
waits AS NOT MATERIALIZED (
    SELECT DISTINCT wt.org_id, wt.customer_id, wt.campaign_id
      FROM waiting AS wt
      LEFT JOIN current_decision AS cd
             ON cd.org_id = wt.org_id
            AND cd.customer_id = wt.customer_id
            AND cd.campaign_id = wt.campaign_id
     WHERE cd.id IS NULL OR wt.rank_at > cd.rank_at
)
SELECT md5(p.org_id::text || ':' || p.customer_id::text || ':' || p.campaign_id::text)::uuid
           AS id,
       LEAST(a.first_attempt_at, m.first_communication_at) AS created_at,
       GREATEST(a.last_attempt_at, m.last_communication_at, d.created_at) AS updated_at,
       p.org_id,
       p.customer_id,
       p.campaign_id,
       cp.product_id,
       COALESCE(a.attempts_total, 0) AS attempts_total,
       COALESCE(a.attempts_successful, 0) AS attempts_successful,
       COALESCE(a.attempts_failed, 0) AS attempts_failed,
       a.first_contacted_at,
       a.last_contacted_at,
       a.last_attempt_at,
       a.last_outcome,
       COALESCE(m.communications_total, 0) AS communications_total,
       m.last_communication_at,
       m.last_communication_status,
       d.id AS decision_id,
       d.version AS decision_version,
       d.status AS decision_status,
       d.source AS decision_source,
       d.engine_resolution,
       d.to_stop,
       d.aggregate_score,
       d.created_at AS decided_at,
       (CASE
            WHEN d.status = 'REQUIRES_REVIEW' THEN 'needs_review'
            WHEN wa.customer_id IS NOT NULL THEN 'awaiting_decision'
            WHEN d.engine_resolution = 'Interested' THEN 'interested'
            WHEN d.engine_resolution = 'Not interested' THEN 'not_interested'
            WHEN COALESCE(m.communications_total, 0) > 0 THEN 'awaiting_decision'
            WHEN COALESCE(a.attempts_successful, 0) > 0 THEN 'contacted'
            ELSE 'not_contacted'
        END)::varchar(24) AS status,
       (CASE
            WHEN d.status = 'REQUIRES_REVIEW' THEN NULL
            WHEN wa.customer_id IS NOT NULL THEN NULL
            WHEN d.engine_resolution IN ('Interested', 'Not interested') THEN d.engine_resolution
            WHEN COALESCE(m.communications_total, 0) > 0 THEN NULL
            WHEN COALESCE(a.attempts_successful, 0) > 0 THEN NULL
            ELSE 'Not contacted'
        END)::varchar(20) AS resolution
  FROM pairs AS p
  JOIN catalog_campaign AS cp ON cp.id = p.campaign_id
  LEFT JOIN attempts AS a
         ON a.org_id = p.org_id AND a.customer_id = p.customer_id AND a.campaign_id = p.campaign_id
  LEFT JOIN communications AS m
         ON m.org_id = p.org_id AND m.customer_id = p.customer_id AND m.campaign_id = p.campaign_id
  LEFT JOIN current_decision AS d
         ON d.org_id = p.org_id AND d.customer_id = p.customer_id AND d.campaign_id = p.campaign_id
  LEFT JOIN waits AS wa
         ON wa.org_id = p.org_id AND wa.customer_id = p.customer_id AND wa.campaign_id = p.campaign_id;
"""

CREATE_VIEW = """
CREATE VIEW customer_campaign_status AS
WITH attempts AS NOT MATERIALIZED (
    SELECT a.org_id,
           COALESCE(c.merged_into_id, a.customer_id) AS customer_id,
           a.campaign_id,
           count(*) AS attempts_total,
           count(*) FILTER (WHERE a.outcome = 'connected') AS attempts_successful,
           count(*) FILTER (WHERE a.outcome <> 'connected') AS attempts_failed,
           min(a.occurred_at) FILTER (WHERE a.outcome = 'connected') AS first_contacted_at,
           max(a.occurred_at) FILTER (WHERE a.outcome = 'connected') AS last_contacted_at,
           min(a.occurred_at) AS first_attempt_at,
           max(a.occurred_at) AS last_attempt_at,
           (array_agg(a.outcome ORDER BY a.occurred_at DESC, a.event_id DESC))[1]::varchar(16)
               AS last_outcome
      FROM contacts_contactattempt AS a
      JOIN customers_customer AS c ON c.id = a.customer_id AND c.org_id = a.org_id
     GROUP BY a.org_id, COALESCE(c.merged_into_id, a.customer_id), a.campaign_id
),
communications AS NOT MATERIALIZED (
    SELECT m.org_id,
           COALESCE(c.merged_into_id, m.customer_id) AS customer_id,
           m.campaign_id,
           count(*) AS communications_total,
           min(m.event_time) AS first_communication_at,
           max(m.event_time) AS last_communication_at,
           (array_agg(m.status ORDER BY m.event_time DESC, m.id DESC))[1]::varchar(16)
               AS last_communication_status
      FROM communications_communication AS m
      JOIN customers_customer AS c ON c.id = m.customer_id AND c.org_id = m.org_id
     GROUP BY m.org_id, COALESCE(c.merged_into_id, m.customer_id), m.campaign_id
),
pairs AS NOT MATERIALIZED (
    SELECT org_id, customer_id, campaign_id FROM attempts
    UNION
    SELECT org_id, customer_id, campaign_id FROM communications
),
current_decision AS NOT MATERIALIZED (
    SELECT DISTINCT ON (w.org_id, w.customer_id, w.campaign_id)
           w.id,
           w.created_at,
           w.version,
           w.status,
           w.engine_resolution,
           w.to_stop,
           w.aggregate_score,
           w.source,
           w.campaign_id,
           w.org_id,
           w.customer_id,
           CASE
               WHEN w.window_id = 'rolling_30d' THEN GREATEST(w.window_end, w.created_at)
               ELSE COALESCE(w.window_end, w.created_at)
           END AS rank_at
      FROM (
           SELECT DISTINCT ON (
                      s.org_id,
                      COALESCE(c.merged_into_id, s.customer_id),
                      s.campaign_id,
                      s.window_id
                  )
                  s.id,
                  s.created_at,
                  s.version,
                  s.status,
                  s.engine_resolution,
                  s.to_stop,
                  s.aggregate_score,
                  s.source,
                  s.campaign_id,
                  s.org_id,
                  COALESCE(c.merged_into_id, s.customer_id) AS customer_id,
                  s.window_id,
                  s.window_end
             FROM (
                  SELECT DISTINCT ON (d.org_id, d.customer_id, d.campaign_id, d.window_id)
                         d.id, d.created_at, d.version, d.status, d.engine_resolution,
                         d.to_stop, d.aggregate_score, d.source, d.campaign_id,
                         d.customer_id, d.org_id, d.window_id, d.window_end
                    FROM decisions_decision AS d
                   ORDER BY d.org_id, d.customer_id, d.campaign_id, d.window_id, d.version DESC
                  ) AS s
             JOIN customers_customer AS c ON c.id = s.customer_id AND c.org_id = s.org_id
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
              w.id DESC
),
waiting AS NOT MATERIALIZED (
    SELECT p.org_id,
           COALESCE(c.merged_into_id, p.customer_id) AS customer_id,
           p.campaign_id,
           CASE
               WHEN p.window_id = 'rolling_30d' THEN GREATEST(p.window_end, p.created_at)
               ELSE p.window_end
           END AS rank_at
      FROM decisions_pendingwindow AS p
      JOIN customers_customer AS c ON c.id = p.customer_id AND c.org_id = p.org_id
),
waits AS NOT MATERIALIZED (
    SELECT DISTINCT wt.org_id, wt.customer_id, wt.campaign_id
      FROM waiting AS wt
      LEFT JOIN current_decision AS cd
             ON cd.org_id = wt.org_id
            AND cd.customer_id = wt.customer_id
            AND cd.campaign_id = wt.campaign_id
     WHERE cd.id IS NULL OR wt.rank_at > cd.rank_at
)
SELECT md5(p.org_id::text || ':' || p.customer_id::text || ':' || p.campaign_id::text)::uuid
           AS id,
       LEAST(a.first_attempt_at, m.first_communication_at) AS created_at,
       GREATEST(a.last_attempt_at, m.last_communication_at, d.created_at) AS updated_at,
       p.org_id,
       p.customer_id,
       p.campaign_id,
       cp.product_id,
       COALESCE(a.attempts_total, 0) AS attempts_total,
       COALESCE(a.attempts_successful, 0) AS attempts_successful,
       COALESCE(a.attempts_failed, 0) AS attempts_failed,
       a.first_contacted_at,
       a.last_contacted_at,
       a.last_attempt_at,
       a.last_outcome,
       COALESCE(m.communications_total, 0) AS communications_total,
       m.last_communication_at,
       m.last_communication_status,
       d.id AS decision_id,
       d.version AS decision_version,
       d.status AS decision_status,
       d.source AS decision_source,
       d.engine_resolution,
       d.to_stop,
       d.aggregate_score,
       d.created_at AS decided_at,
       (CASE
            WHEN d.status = 'REQUIRES_REVIEW' THEN 'needs_review'
            WHEN wa.customer_id IS NOT NULL AND d.to_stop IS NOT TRUE THEN 'awaiting_decision'
            WHEN d.engine_resolution = 'Interested' THEN 'interested'
            WHEN d.engine_resolution = 'Not interested' THEN 'not_interested'
            WHEN COALESCE(m.communications_total, 0) > 0 THEN 'awaiting_decision'
            WHEN COALESCE(a.attempts_successful, 0) > 0 THEN 'contacted'
            ELSE 'not_contacted'
        END)::varchar(24) AS status,
       (CASE
            WHEN d.status = 'REQUIRES_REVIEW' THEN NULL
            WHEN wa.customer_id IS NOT NULL AND d.to_stop IS NOT TRUE THEN NULL
            WHEN d.engine_resolution IN ('Interested', 'Not interested') THEN d.engine_resolution
            WHEN COALESCE(m.communications_total, 0) > 0 THEN NULL
            WHEN COALESCE(a.attempts_successful, 0) > 0 THEN NULL
            ELSE 'Not contacted'
        END)::varchar(20) AS resolution
  FROM pairs AS p
  JOIN catalog_campaign AS cp ON cp.id = p.campaign_id
  LEFT JOIN attempts AS a
         ON a.org_id = p.org_id AND a.customer_id = p.customer_id AND a.campaign_id = p.campaign_id
  LEFT JOIN communications AS m
         ON m.org_id = p.org_id AND m.customer_id = p.customer_id AND m.campaign_id = p.campaign_id
  LEFT JOIN current_decision AS d
         ON d.org_id = p.org_id AND d.customer_id = p.customer_id AND d.campaign_id = p.campaign_id
  LEFT JOIN waits AS wa
         ON wa.org_id = p.org_id AND wa.customer_id = p.customer_id AND wa.campaign_id = p.campaign_id;
"""


class Migration(migrations.Migration):
    dependencies = [("dashboard", "0006_status_waiting")]

    operations = [
        migrations.RunSQL(DROP_VIEW + CREATE_VIEW, reverse_sql=DROP_VIEW + CREATE_VIEW_0006),
    ]
