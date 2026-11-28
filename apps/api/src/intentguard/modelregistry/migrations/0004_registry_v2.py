"""The model registry, second version (ADR-0030): a model version is the project's
(`org` null: the built-ins) or one organization's, built by a `family` of code, with a
checksummed bundle for the families that load one, and a `candidate` status that never
decides.

Existing rows are the built-ins `sync_models` mirrored: they stay the project's, and
take their name as their family (`baseline`, `zeroshot`) before the CHECK is added,
so a row of any other name fails the migration rather than being guessed. Their
status, `active` or `disabled`, is still a status; `0005` writes the promotion row a
disabled one's history needs. `(org, name, version)` with NULLS NOT DISTINCT replaces
`(name, version)`, and an organization has one active version of a name.

Reversed, the migration refuses while an organization owns a model version: dropping
`org` would make it the project's."""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def family_from_name(apps, schema_editor):  # type: ignore[no-untyped-def]
    ModelVersion = apps.get_model("modelregistry", "ModelVersion")
    for row in ModelVersion.objects.all():
        row.family = row.name
        row.save(update_fields=["family"])


def refuse_to_drop_tenant_models(apps, schema_editor):  # type: ignore[no-untyped-def]
    owned = apps.get_model("modelregistry", "ModelVersion").objects.filter(org__isnull=False)
    if owned.exists():
        raise RuntimeError(
            f"modelregistry_modelversion holds {owned.count()} organization model version(s); "
            "reversing 0004_registry_v2 would make them the project's"
        )


FAMILIES = ["baseline", "zeroshot", "tfidf", "onnx_classifier", "llm"]
FAMILY_CHOICES = [
    ("baseline", "Baseline (built in)"),
    ("zeroshot", "Zero-shot NLI (built in)"),
    ("tfidf", "TF-IDF + logistic regression"),
    ("onnx_classifier", "ONNX classifier"),
    ("llm", "LLM"),
]


class Migration(migrations.Migration):
    dependencies = [
        ("modelregistry", "0003_seed_zeroshot"),
        ("orgs", "0008_inbox"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="modelversion",
            name="uniq_modelversion_name_version",
        ),
        migrations.AddField(
            model_name="modelversion",
            name="org",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="%(class)s_set",
                to="orgs.organization",
            ),
        ),
        migrations.AddField(
            model_name="modelversion",
            name="family",
            field=models.CharField(choices=FAMILY_CHOICES, default="baseline", max_length=32),
            preserve_default=False,
        ),
        migrations.RunPython(family_from_name, reverse_code=migrations.RunPython.noop),
        migrations.AddField(
            model_name="modelversion",
            name="artifact_sha256",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="modelversion",
            name="artifact_size",
            field=models.PositiveBigIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="modelversion",
            name="base_model",
            field=models.CharField(blank=True, default="", max_length=255),
        ),
        migrations.AddField(
            model_name="modelversion",
            name="created_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AlterField(
            model_name="modelversion",
            name="kind",
            field=models.CharField(
                choices=[
                    ("sklearn", "scikit-learn"),
                    ("onnx", "ONNX Runtime"),
                    ("hf", "Hugging Face"),
                    ("llm", "LLM (bring your own key)"),
                    ("linear", "Linear model (JSON weights)"),
                ],
                max_length=16,
            ),
        ),
        migrations.AlterField(
            model_name="modelversion",
            name="status",
            field=models.CharField(
                choices=[("candidate", "Candidate"), ("active", "Active"), ("disabled", "Disabled")],
                default="candidate",
                max_length=16,
            ),
        ),
        migrations.AddConstraint(
            model_name="modelversion",
            constraint=models.UniqueConstraint(
                fields=("org", "name", "version"),
                name="uniq_modelversion_org_name_version",
                nulls_distinct=False,
            ),
        ),
        migrations.AddConstraint(
            model_name="modelversion",
            constraint=models.UniqueConstraint(
                condition=models.Q(("org__isnull", False), ("status", "active")),
                fields=("org", "name"),
                name="uniq_modelversion_active_name",
            ),
        ),
        migrations.AddConstraint(
            model_name="modelversion",
            constraint=models.CheckConstraint(
                condition=models.Q(("family__in", FAMILIES)), name="ck_modelversion_family"
            ),
        ),
        migrations.AddConstraint(
            model_name="modelversion",
            constraint=models.CheckConstraint(
                condition=models.Q(("status__in", ["candidate", "active", "disabled"])),
                name="ck_modelversion_status",
            ),
        ),
        migrations.AddConstraint(
            model_name="modelversion",
            constraint=models.CheckConstraint(
                condition=models.Q(("is_default", False), ("org__isnull", True), _connector="OR"),
                name="ck_modelversion_default_is_project",
            ),
        ),
        migrations.AddConstraint(
            model_name="modelversion",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("family__in", ["baseline", "zeroshot"]), _negated=True),
                    ("org__isnull", True),
                    _connector="OR",
                ),
                name="ck_modelversion_builtin_is_project",
            ),
        ),
        migrations.AddConstraint(
            model_name="modelversion",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("artifact_sha256__regex", "^[0-9a-f]{64}$"),
                        ("artifact_size__gt", 0),
                        ("family__in", ["tfidf", "onnx_classifier"]),
                        models.Q(("artifact_uri", ""), _negated=True),
                    ),
                    models.Q(
                        models.Q(("family__in", ["tfidf", "onnx_classifier"]), _negated=True),
                        ("artifact_sha256", ""),
                        ("artifact_size__isnull", True),
                        ("artifact_uri", ""),
                    ),
                    _connector="OR",
                ),
                name="ck_modelversion_artifact",
            ),
        ),
        # Last forward (a no-op), so first on the way back, before `org` is dropped.
        migrations.RunPython(migrations.RunPython.noop, reverse_code=refuse_to_drop_tenant_models),
    ]
