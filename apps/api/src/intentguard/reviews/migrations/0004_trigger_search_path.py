"""A fixed `search_path` and schema-qualified tables for `intentguard_review_has_audit_event` and
`intentguard_human_decision_has_review` (ADR-0038, "Left for 5.1a"; ADR-0039).

They read `audit_auditevent` and `reviews_review` by bare name, so the caller's `search_path`
chose the table, and a temporary table of that name stood in for it: a review committed with no
audit event that way (found in the review of 5.0, which took `TEMPORARY` from the runtime role).
Each is created again with `SET search_path = pg_catalog, public, pg_temp` (`pg_temp` last, so
nothing temporary is found first) and every table it reads named `public.`. Nothing else
changes: each body below is the one `reviews/0003` wrote, and
`tests/integration/test_trigger_search_path.py` holds the two to each other. They still run as
their caller (no SECURITY DEFINER), so they read under the session's tenancy scope.

`CREATE OR REPLACE` keeps a function's owner and privileges, so no grant changes and the role
script need not run again (it must after a migration that creates or replaces a view). Reversed,
each function is created again as it was, which also clears the setting.
"""

from django.db import migrations

REVIEW_HAS_AUDIT_EVENT = """
CREATE OR REPLACE FUNCTION intentguard_review_has_audit_event() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path = pg_catalog, public, pg_temp
    AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM public.audit_auditevent
         WHERE org_id = NEW.org_id AND subject_type = 'review' AND subject_id = NEW.id
    ) THEN
        RAISE EXCEPTION 'reviews_review % has no audit event', NEW.id
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NULL;
END;
$$;
"""
REVIEW_HAS_AUDIT_EVENT_BEFORE = """
CREATE OR REPLACE FUNCTION intentguard_review_has_audit_event() RETURNS trigger AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM audit_auditevent
         WHERE org_id = NEW.org_id AND subject_type = 'review' AND subject_id = NEW.id
    ) THEN
        RAISE EXCEPTION 'reviews_review % has no audit event', NEW.id
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
"""

HUMAN_DECISION_HAS_REVIEW = """
CREATE OR REPLACE FUNCTION intentguard_human_decision_has_review() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path = pg_catalog, public, pg_temp
    AS $$
BEGIN
    IF NEW.source <> 'engine' AND NOT EXISTS (
        SELECT 1 FROM public.reviews_review WHERE resulting_decision_id = NEW.id
    ) THEN
        RAISE EXCEPTION 'decisions_decision % (source %) has no review', NEW.id, NEW.source
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NULL;
END;
$$;
"""
HUMAN_DECISION_HAS_REVIEW_BEFORE = """
CREATE OR REPLACE FUNCTION intentguard_human_decision_has_review() RETURNS trigger AS $$
BEGIN
    IF NEW.source <> 'engine' AND NOT EXISTS (
        SELECT 1 FROM reviews_review WHERE resulting_decision_id = NEW.id
    ) THEN
        RAISE EXCEPTION 'decisions_decision % (source %) has no review', NEW.id, NEW.source
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
"""

# Each function with the definition this migration gives it, and the one it had.
FUNCTIONS = {
    "intentguard_review_has_audit_event": (REVIEW_HAS_AUDIT_EVENT, REVIEW_HAS_AUDIT_EVENT_BEFORE),
    "intentguard_human_decision_has_review": (HUMAN_DECISION_HAS_REVIEW, HUMAN_DECISION_HAS_REVIEW_BEFORE),
}


class Migration(migrations.Migration):
    dependencies = [("reviews", "0003_audit_invariants")]

    operations = [
        migrations.RunSQL(after, reverse_sql=before) for after, before in FUNCTIONS.values()
    ]
