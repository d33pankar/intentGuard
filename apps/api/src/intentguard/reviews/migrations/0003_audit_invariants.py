"""EC4b in the database (ADR-0019): a review commits only with its audit event, and
a human decision version only with the review that produced it.

Both are constraint triggers, DEFERRABLE INITIALLY DEFERRED, so they check at
commit (or at `SET CONSTRAINTS ALL IMMEDIATE`) and the rows may be written in
any order inside the transaction. Test transactions see them too: pytest-django
runs `check_constraints()` at teardown.
"""

from django.db import migrations

REVIEW_HAS_AUDIT_EVENT = """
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

CREATE_TRIGGERS = """
CREATE CONSTRAINT TRIGGER ctrg_review_audit_event
    AFTER INSERT ON reviews_review
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION intentguard_review_has_audit_event();
CREATE CONSTRAINT TRIGGER ctrg_decision_human_review
    AFTER INSERT ON decisions_decision
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION intentguard_human_decision_has_review();
"""

DROP_TRIGGERS = """
DROP TRIGGER IF EXISTS ctrg_decision_human_review ON decisions_decision;
DROP TRIGGER IF EXISTS ctrg_review_audit_event ON reviews_review;
"""


def refuse_to_drop_reviews(apps, schema_editor):  # type: ignore[no-untyped-def]
    """Reviews are history (ADR-0019): a reverse that would drop them is refused."""
    Review = apps.get_model("reviews", "Review")
    reviews = Review.objects.count()
    if reviews:
        raise RuntimeError(
            f"reviews_review holds {reviews} review(s); reversing past 0003_audit_invariants "
            "would drop the review history and the invariants that protect it"
        )


class Migration(migrations.Migration):
    dependencies = [
        ("reviews", "0002_review_append_only"),
        ("audit", "0002_auditevent_append_only"),  # the events the triggers rely on are immutable
        ("decisions", "0005_decision_provenance"),
    ]

    operations = [
        # Last forward (a no-op), so first on the way back: reversing past this point would
        # drop the review history that `decisions/0005` later refuses to leave orphaned.
        migrations.RunPython(migrations.RunPython.noop, reverse_code=refuse_to_drop_reviews),
        migrations.RunSQL(
            REVIEW_HAS_AUDIT_EVENT,
            reverse_sql="DROP FUNCTION IF EXISTS intentguard_review_has_audit_event();",
        ),
        migrations.RunSQL(
            HUMAN_DECISION_HAS_REVIEW,
            reverse_sql="DROP FUNCTION IF EXISTS intentguard_human_decision_has_review();",
        ),
        migrations.RunSQL(CREATE_TRIGGERS, reverse_sql=DROP_TRIGGERS),
    ]
