"""Promotions (ADR-0030): every change of a model version's status is a row, and the
status is the database's fact, not the service's.

- `modelregistry_modelpromotion` is append-only (`trg_modelpromotion_append_only`).
  Its CHECKs hold each action to its moves, a reason to 10-500 characters, a person
  behind every promotion and demotion, and the evidence to a JSON array of at most 20
  run ids, at least one for a promotion (`ck_modelpromotion_evidence`).
- A deferred constraint trigger, like `reviews/0003`'s, checks at commit (or at `SET
  CONSTRAINTS ... IMMEDIATE`) every version a statement inserted or whose status or
  owner it changed, and every version a promotion was written for: walked oldest
  first, its promotions start where a version starts (`active` for the project's
  built-ins, `candidate` for an organization's), each moves from where the one before
  it left, each belongs to the version's owner, and the version's status is where the
  newest left it. A status changed without its promotion row, or a promotion written
  without its status, fails at commit. "Newest" is the database's statement time
  (`created_at`), then the id: the service writes each one under the version's row
  lock.

A built-in disabled before promotions existed gets the promotion row its history
needs, written as the system. Reversed, the migration refuses while any other
promotion exists.
"""

import functools
import operator
import uuid

import django.db.models.deletion
import django.db.models.functions.datetime
import django.db.models.functions.text
import django.db.models.lookups
from django.conf import settings
from django.db import migrations, models

TRANSITIONS = [
    ("promote", "candidate", "active"),
    ("demote", "active", "candidate"),
    ("disable", "candidate", "disabled"),
    ("disable", "active", "disabled"),
    ("enable", "disabled", "candidate"),
    ("enable", "disabled", "active"),
]
STATUS_CHOICES = [("candidate", "Candidate"), ("active", "Active"), ("disabled", "Disabled")]
DISABLED_BEFORE = (
    "Disabled before promotions were recorded (migration modelregistry 0005_promotions)."
)

EVIDENCE_CHECK = """
ALTER TABLE modelregistry_modelpromotion ADD CONSTRAINT ck_modelpromotion_evidence CHECK (
    CASE WHEN jsonb_typeof(evidence_run_ids) = 'array'
         THEN jsonb_array_length(evidence_run_ids) <= 20
              AND (action <> 'promote' OR jsonb_array_length(evidence_run_ids) >= 1)
         ELSE false
    END
);
"""
DROP_EVIDENCE_CHECK = (
    "ALTER TABLE modelregistry_modelpromotion DROP CONSTRAINT IF EXISTS ck_modelpromotion_evidence;"
)

APPEND_ONLY = """
CREATE TRIGGER trg_modelpromotion_append_only
    BEFORE UPDATE OR DELETE ON modelregistry_modelpromotion
    FOR EACH ROW EXECUTE FUNCTION intentguard_forbid_change();
"""
DROP_APPEND_ONLY = (
    "DROP TRIGGER IF EXISTS trg_modelpromotion_append_only ON modelregistry_modelpromotion;"
)

STATUS_PROMOTED = """
CREATE OR REPLACE FUNCTION intentguard_model_status_promoted() RETURNS trigger AS $$
DECLARE
    model_id uuid;
    model_org uuid;
    model_status text;
    expected text;
    promotion record;
BEGIN
    IF TG_TABLE_NAME = 'modelregistry_modelpromotion' THEN
        model_id := NEW.model_version_id;
    ELSE
        model_id := NEW.id;
    END IF;
    -- The version as it is at the check, not as the queued event saw it.
    SELECT org_id, status INTO model_org, model_status
      FROM modelregistry_modelversion WHERE id = model_id;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    expected := CASE WHEN model_org IS NULL THEN 'active' ELSE 'candidate' END;
    FOR promotion IN
        SELECT id, org_id, from_status, to_status FROM modelregistry_modelpromotion
         WHERE model_version_id = model_id
         ORDER BY created_at, id
    LOOP
        IF promotion.org_id IS DISTINCT FROM model_org THEN
            RAISE EXCEPTION 'modelregistry_modelpromotion % belongs to another owner than its model version %',
                promotion.id, model_id
                USING ERRCODE = 'integrity_constraint_violation',
                      CONSTRAINT = 'model_promotion_owner';
        END IF;
        IF promotion.from_status <> expected THEN
            RAISE EXCEPTION 'modelregistry_modelpromotion % moves model version % from %, which it was not (%)',
                promotion.id, model_id, promotion.from_status, expected
                USING ERRCODE = 'integrity_constraint_violation',
                      CONSTRAINT = 'model_promotion_history';
        END IF;
        expected := promotion.to_status;
    END LOOP;
    IF model_status <> expected THEN
        RAISE EXCEPTION 'modelregistry_modelversion % is %, but its promotions leave it %',
            model_id, model_status, expected
            USING ERRCODE = 'integrity_constraint_violation',
                  CONSTRAINT = 'model_status_promoted';
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
"""

CREATE_STATUS_TRIGGERS = """
CREATE CONSTRAINT TRIGGER ctrg_modelversion_status_promoted
    AFTER INSERT OR UPDATE OF status, org_id ON modelregistry_modelversion
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION intentguard_model_status_promoted();
CREATE CONSTRAINT TRIGGER ctrg_modelpromotion_status_promoted
    AFTER INSERT ON modelregistry_modelpromotion
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION intentguard_model_status_promoted();
"""
DROP_STATUS_TRIGGERS = """
DROP TRIGGER IF EXISTS ctrg_modelpromotion_status_promoted ON modelregistry_modelpromotion;
DROP TRIGGER IF EXISTS ctrg_modelversion_status_promoted ON modelregistry_modelversion;
"""


def _transitions() -> models.Q:
    return functools.reduce(
        operator.or_,
        (
            models.Q(action=action, from_status=before, to_status=after)
            for action, before, after in TRANSITIONS
        ),
    )


def record_disabled_builtins(apps, schema_editor):  # type: ignore[no-untyped-def]
    """A built-in disabled before this migration gets the row its history needs."""
    ModelVersion = apps.get_model("modelregistry", "ModelVersion")
    ModelPromotion = apps.get_model("modelregistry", "ModelPromotion")
    for row in ModelVersion.objects.filter(org__isnull=True, status="disabled"):
        ModelPromotion.objects.create(
            id=uuid.uuid7(),
            org=None,
            model_version=row,
            action="disable",
            from_status="active",
            to_status="disabled",
            actor=None,
            reason=DISABLED_BEFORE,
            evidence_run_ids=[],
        )


def refuse_to_drop_history(apps, schema_editor):  # type: ignore[no-untyped-def]
    """Promotions are history (ADR-0030): a reverse that would drop them is refused,
    the rows this migration wrote for disabled built-ins excepted."""
    rows = (
        apps.get_model("modelregistry", "ModelPromotion")
        .objects.exclude(actor__isnull=True, action="disable", reason=DISABLED_BEFORE)
        .count()
    )
    if rows:
        raise RuntimeError(
            f"modelregistry_modelpromotion holds {rows} row(s); reversing would drop them"
        )


class Migration(migrations.Migration):
    dependencies = [
        ("modelregistry", "0004_registry_v2"),
        ("orgs", "0008_inbox"),
        ("catalog", "0002_policy_append_only"),  # creates intentguard_forbid_change()
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="ModelPromotion",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid7, editable=False, primary_key=True, serialize=False
                    ),
                ),
                (
                    "created_at",
                    models.DateTimeField(
                        db_default=django.db.models.functions.datetime.Now(), db_index=True
                    ),
                ),
                (
                    "action",
                    models.CharField(
                        choices=[
                            ("promote", "Promote"),
                            ("demote", "Demote"),
                            ("disable", "Disable"),
                            ("enable", "Enable"),
                        ],
                        max_length=16,
                    ),
                ),
                ("from_status", models.CharField(choices=STATUS_CHOICES, max_length=16)),
                ("to_status", models.CharField(choices=STATUS_CHOICES, max_length=16)),
                ("reason", models.CharField(max_length=500)),
                ("evidence_run_ids", models.JSONField(blank=True, default=list)),
                (
                    "actor",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "model_version",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="promotions",
                        to="modelregistry.modelversion",
                    ),
                ),
                (
                    "org",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="orgs.organization",
                    ),
                ),
            ],
            options={
                "ordering": ["-created_at", "-id"],
                "constraints": [
                    models.CheckConstraint(
                        condition=_transitions(), name="ck_modelpromotion_transition"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            django.db.models.lookups.GreaterThanOrEqual(
                                django.db.models.functions.text.Length("reason"), 10
                            )
                        )
                        & models.Q(
                            django.db.models.lookups.LessThanOrEqual(
                                django.db.models.functions.text.Length("reason"), 500
                            )
                        ),
                        name="ck_modelpromotion_reason",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(("action__in", ["promote", "demote"]), _negated=True),
                            ("actor__isnull", False),
                            _connector="OR",
                        ),
                        name="ck_modelpromotion_actor",
                    ),
                ],
            },
        ),
        migrations.RunSQL(EVIDENCE_CHECK, reverse_sql=DROP_EVIDENCE_CHECK),
        migrations.RunSQL(APPEND_ONLY, reverse_sql=DROP_APPEND_ONLY),
        # Before the constraint triggers: rows written after them would leave trigger
        # events pending, and the foreign keys Django adds at the migration's end are an
        # ALTER TABLE, which Postgres refuses then. The rows are consistent as written.
        migrations.RunPython(record_disabled_builtins, reverse_code=migrations.RunPython.noop),
        migrations.RunSQL(
            STATUS_PROMOTED,
            reverse_sql="DROP FUNCTION IF EXISTS intentguard_model_status_promoted();",
        ),
        migrations.RunSQL(CREATE_STATUS_TRIGGERS, reverse_sql=DROP_STATUS_TRIGGERS),
        # Last forward (a no-op), so first on the way back: promotions are history.
        migrations.RunPython(migrations.RunPython.noop, reverse_code=refuse_to_drop_history),
    ]
